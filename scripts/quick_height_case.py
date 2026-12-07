"""Render normal and eye-pixelated height cases through the local PhotoCraft MCP.

The caller must visually locate the child, complete people bounds, and eyes in
each original image. Coordinates are deliberately not guessed or reused.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
import time
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.covers import display_title
from app.layout import LayoutError, fit_text, validate_mapping
from app.models import Mapping
from app.photocraft import PhotoCraft, flatten
from app.psd_verify import export_verified_psd
from app.templates import HEIGHT_TEMPLATE_IDS
from scripts.case_workspace import case_workspace, publish_file
from scripts.photo_brightness import brighten_source
from scripts.height_alignment import prepare_geometry, aligned_comparison, reference_subject_ratio, transformed_bounds


TEMPLATES = HEIGHT_TEMPLATE_IDS

def available_paths(output_dir, template_name, name):
    for number in range(1, 10000):
        suffix = '' if number == 1 else f'_{number}'
        paths = [output_dir / f'{template_name}_{name}_{v}{suffix}.{ext}' for v, ext in
                 [('正常版', 'jpg'), ('隐私版', 'jpg'), ('可编辑', 'psd')]]
        if not any(os.path.lexists(p) for p in paths):
            return paths
    raise FileExistsError('无法找到可用的成品文件名。')


def batch(engine, steps):
    if not steps:
        return []
    result = engine.call('command_batch', {'steps': steps, 'stop_on_error': True})
    if result.get('failed') or result.get('completed') != len(steps):
        raise LayoutError('PhotoCraft 批量处理失败：' + str(result))
    return [item['result'] for item in result['results']]


def command(identifier, **params):
    return {'id': identifier, 'params': params}


def bounds(layer):
    x, y, w, h = layer['bounds']
    return [x, y, x + w, y + h]


def validate_photo(photo, width, height):
    hx, hy = photo['head']
    fy = photo['feet']
    left, top, right, bottom = photo['people']
    ex0, ey0, ex1, ey1 = photo['eyes']
    numbers = [hx, hy, fy, left, top, right, bottom, ex0, ey0, ex1, ey1]
    if any(not isinstance(n, (int, float)) or isinstance(n, bool) or not math.isfinite(n) for n in numbers):
        raise ValueError('定位坐标必须是有限数字。')
    if not (0 <= left < right <= width and 0 <= top < bottom <= height and
            left <= hx <= right and top <= hy < fy <= bottom and
            0 <= ex0 < ex1 <= width and 0 <= ey0 < ey1 <= height and
            ex0 <= hx <= ex1 and hy <= ey0 < ey1 <= hy + (fy-hy)*.25):
        raise ValueError('人物或眼部范围与照片/孩子位置不符，请重新核对。')
    extra = photo.get('additionalChildEyes', [])
    if not isinstance(extra, list):
        raise ValueError('additionalChildEyes 须为其他孩子的双眼矩形列表。')
    for box in extra:
        if (not isinstance(box, list) or len(box) != 4 or
                not all(isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n) for n in box)):
            raise ValueError('每个其他孩子的双眼范围须含四个有限数字。')
        x0, y0, x1, y1 = box
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
            raise ValueError('其他孩子的双眼范围超出照片或为空。')


def pixelate_child_eyes(engine, field, photo, matrix):
    # Work on this photo's layer only, after exporting the unmasked JPG and PSD.
    frame = field.rect
    steps = [command('layer.select', layer=photo['_layer'])]
    for index, box in enumerate([photo['eyes'], *photo.get('additionalChildEyes', [])]):
        x0, y0, x1, y1 = transformed_bounds(matrix, box)
        x = math.floor(max(frame.x, x0))
        y = math.floor(max(frame.y, y0))
        w = math.ceil(min(frame.x + frame.width, x1)) - x
        h = math.ceil(min(frame.y + frame.height, y1)) - y
        if index == 0 and (w < 20 or h < 12):
            raise LayoutError('眼部打码区域过小，请重新核对。')
        if w > 0 and h > 0:
            steps.extend([command('select.rect', x=x, y=y, width=w, height=h),
                          command('filter.pixelate.mosaic', cellSize=24), command('select.deselect')])
    batch(engine, steps)


def validate_case(spec):
    template_name = spec['template']
    if template_name not in TEMPLATES:
        raise ValueError('快速处理目前支持' + '、'.join(TEMPLATES) + '身高模板。')
    auto_brighten = spec.get('autoBrighten', True)
    if not isinstance(auto_brighten, bool):
        raise ValueError('autoBrighten 必须为 true 或 false。')
    values = dict(spec['values'])
    required = {'mainTitle', 'resultTitle', 'name', 'ageValue', 'beforeDateRaw',
                'beforeHeightValue', 'afterDateRaw', 'afterHeightValue'}
    if template_name in ('武侯', '西安', '青羊'):
        required.add('ageLabel')
    if not required.issubset(values) or any(not isinstance(values[k], str) or not values[k].strip() for k in required):
        raise ValueError('请完整提供模板所需文字字段，数值和日期保持原文。')
    for key in ('mainTitle', 'resultTitle'):
        values[key] = display_title(values[key])
        if not values[key].strip():
            raise ValueError('标题去除标点后不能为空。')
    if any(c in values['name'] for c in '\\/:*?"<>|') or values['name'] in ('.', '..'):
        raise ValueError('姓名不能包含文件名特殊字符。')
    # Only the geometry calculation needs a machine-readable decimal separator.
    decimal_input = str.maketrans({'·': '.', '．': '.', '点': '.'})
    heights = [float(values[k].translate(decimal_input)) for k in ('beforeHeightValue', 'afterHeightValue')]
    if not all(math.isfinite(h) and 20 <= h <= 250 for h in heights):
        raise ValueError('身高数值无效。')
    layout = spec.get('layout', {})
    if not isinstance(layout, dict):
        raise ValueError('layout 须为包含排版参数的对象。')
    subject_ratio = layout.get('subjectHeightRatio', reference_subject_ratio(heights))
    photos = [dict(spec['photos'][k]) for k in ('before', 'after')]
    return template_name, auto_brighten, values, heights, subject_ratio, photos


def photo_source(photo):
    source = Path(photo['path']).resolve(strict=True)
    if source.suffix.lower() not in ('.jpg', '.jpeg', '.png', '.webp'):
        raise ValueError('照片须为 JPG、PNG 或 WebP。')
    return source


def comparison_item(photo, size, field, layers, height_cm):
    validate_photo(photo, *size)
    geo = prepare_geometry(photo, *size)
    line = bounds(layers[field.annotation_line_id])
    annotations = [bounds(layers[i]) for i in set(field.annotation_layer_ids) | {field.annotation_line_id}]
    cx, cy = (line[0]+line[2])/2, (line[1]+line[3])/2
    return dict(**geo, rect=field.rect, matrix=[1, 0, 0, 1, field.rect.x+field.rect.width/2-geo['center_x'], 0],
                height_cm=height_cm, annotation_margins={'left':cx-min(b[0] for b in annotations)+4,
                'right':max(b[2] for b in annotations)-cx+4, 'top':cy-min(b[1] for b in annotations)+4})


def check_layout(spec):
    template_name, _, _, heights, subject_ratio, photos = validate_case(spec)
    data = Path(os.environ.get('PSD_STUDIO_DATA', ROOT/'data')).resolve()
    template = data / 'templates' / TEMPLATES[template_name]
    mapping = Mapping.model_validate_json((template/'mapping.json').read_text(encoding='utf-8'))
    inspection = json.loads((template/'inspection.json').read_text(encoding='utf-8'))
    layers = validate_mapping(mapping, inspection)
    dimensions, items = {}, []
    for key, photo, field, cm in zip(('before', 'after'), photos, mapping.photos, heights):
        with Image.open(photo_source(photo)) as image:
            size = image.size[::-1] if image.getexif().get(274,1) in (5,6,7,8) else image.size
        try:
            items.append(comparison_item(photo, size, field, layers, cm))
        except (TypeError, ValueError, KeyError) as error:
            raise LayoutError(f'{field.label}定位参数无效（{size[0]}×{size[1]}px）：{error}') from error
        dimensions[key] = {'width':size[0], 'height':size[1]}
    return {'status':'completed', 'photos':dimensions, 'annotation_source':'template_inspection',
            'alignment':aligned_comparison(items, mapping.height_comparison.baseline_inset, subject_ratio)}


def render(spec, output_dir, work_root=None, preview_only=False):
    start = time.perf_counter()
    template_name, auto_brighten, values, heights, subject_ratio, photos = validate_case(spec)
    photo_lighting = {}
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    result_paths = available_paths(output_dir, template_name, values['name'])
    if preview_only:
        result_paths = result_paths[:2]
    settings = Settings()
    template = settings.root / 'templates' / TEMPLATES[template_name]
    mapping = Mapping.model_validate_json((template / 'mapping.json').read_text(encoding='utf-8'))

    with case_workspace(output_dir, '.height-case-', work_root) as tmp:
        work = Path(tmp).resolve()
        shutil.copyfile(template / 'template.psd', work / 'template.psd')
        for key, photo in zip(('before', 'after'), photos):
            source = photo_source(photo)
            ext = source.suffix.lower()
            photo['_staged'] = work / (key + ext)
            shutil.copyfile(source, photo['_staged'])

        with PhotoCraft(settings.values['engine_path'], work) as engine:
            opened = engine.call('doc_open', {'path': str(work / 'template.psd')})
            doc = opened['index']
            document = engine.call('doc_inspect')
            validate_mapping(mapping, document)
            layers = {layer['id']: layer for layer in flatten(document['layers'])}
            hidden = set(mapping.hide_layer_ids)
            for field in mapping.photos:
                hidden.update(field.hide_layer_ids)
            batch(engine, [command('layer.setProps', layer=i, visible=False) for i in sorted(hidden)])

            text_results = batch(engine, [command('type.edit', layer=f.layer_id,
                                text=f.format_template.format(**values)) for f in mapping.texts])
            moves = []
            for field, info in zip(mapping.texts, text_results):
                text = field.format_template.format(**values)
                if info['text'] != text or not info.get('bounds'):
                    raise LayoutError(f'{field.label}文字未完整显示。')
                x0, y0, x1, y1 = info['bounds']
                if x1 - x0 > field.rect.width + 2 or y1 - y0 > field.rect.height + 2:
                    x0, y0, x1, y1 = fit_text(engine, field, text, edited=info, positioned=False)['bounds']
                if field.key in ('name', 'age') or (template_name == '青羊' and field.key == 'before_height'):
                    dx = field.rect.x + 10 - x0
                elif field.key in ('headline', 'growth') or (template_name == '青羊' and field.key == 'patient'):
                    dx = field.rect.x + field.rect.width / 2 - (x0 + x1) / 2
                else:
                    dx = 0
                if dx:
                    moves.append(command('edit.transform', layer=field.layer_id, matrix=[1, 0, 0, 1, dx, 0]))
            batch(engine, moves)
            # Text edits can change annotation bounds; use the final geometry,
            # not the cached preview of the original template text.
            layers = {layer['id']: layer for layer in flatten(engine.call('doc_inspect')['layers'])}

            comparison_items = []
            for key, field, photo, height_cm in zip(('before', 'after'), mapping.photos, photos, heights):
                source = engine.call('doc_open', {'path': str(photo['_staged'])})
                try:
                    source_state = engine.call('doc_inspect')
                    comparison_items.append(comparison_item(photo, (source['width'], source['height']), field, layers, height_cm))
                    photo_lighting[key] = brighten_source(
                        engine, photo, work / f'{key}-meter.png', enabled=auto_brighten)
                    copied = engine.command('layer.copyToDocument', document=doc, source=source['index'],
                                            layers=[source_state['activeLayer']])
                finally:
                    engine.call('doc_close', {'index': source['index']})
                    engine.call('doc_select', {'index': doc})
                photo['_layer'] = copied['layers'][0]
            comparison = aligned_comparison(comparison_items, mapping.height_comparison.baseline_inset, subject_ratio)
            steps = []
            for field, photo, placed in zip(mapping.photos, photos, comparison['photos']):
                line = bounds(layers[field.annotation_line_id])
                dx = placed['head_x'] - (line[0] + line[2])/2
                dy = placed['head_y'] - (line[1] + line[3])/2
                annotation_ids = sorted(set(field.annotation_layer_ids) | {field.annotation_line_id})
                for lid in annotation_ids:
                    b = bounds(layers[lid])
                    if not (field.rect.x + 4 <= b[0]+dx and b[2]+dx <= field.rect.x+field.rect.width-4 and
                            field.rect.y+4 <= b[1]+dy and b[3]+dy <= field.rect.y+field.rect.height-4):
                        raise LayoutError(f'{field.label}头顶标注超出照片区域。')
                # PhotoCraft 0.20.2 moves linked layers together. Transform the
                # line and its height label once, or each per-layer call moves
                # the same linked pair again. Keep their original PSD linkage.
                steps.append(command('edit.transform', layers=annotation_ids, matrix=[1,0,0,1,dx,dy]))
                steps.extend([command('edit.transform', layer=photo['_layer'], matrix=placed['matrix']),
                              command('layer.moveTo', layer=photo['_layer'], target=field.anchor_layer_id, position='above'),
                              command('layer.setProps', layer=photo['_layer'], clipped=field.clip_to_anchor)])
            batch(engine, steps)

            final_state = engine.call('doc_inspect')
            current = {l['id']: l for l in flatten(final_state['layers'])}
            for field in mapping.texts:
                if current[field.layer_id].get('text', {}).get('text') != field.format_template.format(**values):
                    raise LayoutError(f'{field.label}文字校验失败。')
            for field, placed in zip(mapping.photos, comparison['photos']):
                x0, y0, x1, y1 = bounds(current[field.annotation_line_id])
                if abs((x0+x1)/2-placed['head_x']) > 3 or abs((y0+y1)/2-placed['head_y']) > 3:
                    raise LayoutError(f'{field.label}红线未对齐头顶。')
            engine.call('doc_export', {'path': str(work / 'normal.jpg'), 'quality': 95})

            if not preview_only:
                def verify_layers(check):
                    if check['width'] != document['width'] or check['height'] != document['height'] or len(list(flatten(check['layers']))) < 3:
                        raise LayoutError('PSD 回读的尺寸或图层异常。')

                export_verified_psd(engine, doc, work / 'editable.psd', verify_layers)
            for field, photo, placed in zip(mapping.photos, photos, comparison['photos']):
                pixelate_child_eyes(engine, field, photo, placed['matrix'])
            engine.call('doc_export', {'path': str(work / 'private.jpg'), 'quality': 95})
        for image_path in (work / 'normal.jpg', work / 'private.jpg'):
            with Image.open(image_path) as image:
                if image.format != 'JPEG' or image.size != (document['width'], document['height']):
                    raise LayoutError('导出的 JPG 格式或尺寸异常。')
                image.verify()
        for src, dest in zip((work / 'normal.jpg', work / 'private.jpg', work / 'editable.psd'), result_paths):
            publish_file(src, dest)
    return {'files': [str(p) for p in result_paths], 'seconds': round(time.perf_counter()-start, 2),
            'pixels_per_cm': comparison['pixels_per_cm'], 'baseline_y': comparison['baseline_y'],
            'photo_lighting': photo_lighting, 'alignment': comparison,
            **({'preview_only': True} if preview_only else {})}


def with_height_fields(fields, coordinates, work_root=None):
    visual = bool(fields.get('additionalPictureInstructions'))
    required_keys = {'before', 'after'}
    allowed_keys = required_keys | ({'autoBrighten'} if visual else set())
    if not isinstance(coordinates, dict) or not required_keys <= coordinates.keys() <= allowed_keys:
        raise ValueError('坐标文件必须包含 before 和 after。')
    photos = {}
    for key in ('before', 'after'):
        points = coordinates[key]
        required = {'head', 'feet', 'feetX', 'people', 'eyes'}
        optional = {'upright', 'additionalChildEyes', 'protectedTorsoBottom'}
        if visual:
            optional.add('preparedPath')
        if not isinstance(points, dict) or not required <= points.keys() <= required | optional:
            raise ValueError('请填写每张照片的实际坐标；照片路径与文案由原任务提供。')
        points = dict(points)
        source = fields['photos'][key]['path']
        if 'preparedPath' in points:
            prepared = points.pop('preparedPath')
            if not work_root or not isinstance(prepared, str) or not prepared.strip():
                raise ValueError('处理后的照片须放在 --work-root 工作目录内。')
            work = Path(work_root).resolve(strict=True)
            candidate = work / prepared
            resolved = candidate.resolve(strict=True)
            if (not resolved.is_relative_to(work) or not resolved.is_file() or candidate.is_symlink() or
                    resolved.stat().st_nlink != 1):
                raise ValueError('处理后的照片须为 --work-root 内的独立文件。')
            source = str(resolved)
        photos[key] = {**points, 'path': source}
    result = {**fields, 'photos': photos}
    if 'autoBrighten' in coordinates:
        result['autoBrighten'] = coordinates['autoBrighten']
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', help='UTF-8 JSON 路径，或 - 从标准输入读取')
    parser.add_argument('--compact', action='store_true', help='仅输出成品路径、耗时和底部裁切摘要')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check-layout', action='store_true', help='用原图尺寸和模板几何预检，输出 JSON')
    mode.add_argument('--preview-only', action='store_true', help='渲染正常版和隐私版 JPG，跳过 PSD 导出及回读')
    parser.add_argument('--fields', type=Path, help='本机提取的身高文案及照片路径；此时 spec 只需前后坐标')
    parser.add_argument('--output', type=Path, help='成品目录；同名自动编号')
    parser.add_argument('--work-root', type=Path, help='在指定目录内创建新工作文件夹并保留，供机器人隔离任务与后续调整')
    args = parser.parse_args()
    try:
        data = sys.stdin.read() if args.spec == '-' else Path(args.spec).read_text(encoding='utf-8-sig')
        spec = json.loads(data)
        if args.fields:
            spec = with_height_fields(json.loads(args.fields.read_text(encoding='utf-8-sig')), spec, args.work_root)
        if args.check_layout:
            result = check_layout(spec)
        else:
            result = render(spec, args.output or Settings().values['output_root'], args.work_root, preview_only=args.preview_only)
    except (OSError, TypeError, ValueError, KeyError, AttributeError) as error:
        if not args.check_layout:
            raise
        result = {'status':'failed', 'error':str(error), 'diagnostics':getattr(error, 'diagnostics', None)}
        print(json.dumps(result, ensure_ascii=False))
        return 2
    if args.compact and not args.check_layout:
        alignment = result['alignment']
        result = {key: result[key] for key in ('files', 'seconds')}
        if args.preview_only:
            result['preview_only'] = True
        result['alignment'] = {'doctor_bottom_relaxed': alignment['doctor_bottom_relaxed'],
                               'photos': [{'bottom_below_feet_clipped_px':p['bottom_below_feet_clipped_px']}
                                          for p in alignment['photos']]}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    sys.exit(main())
