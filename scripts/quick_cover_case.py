"""Batch local PhotoCraft covers with the saved Wuhou/Nanchang mappings."""
import argparse
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from PIL import Image, ImageChops, ImageStat

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import Settings
from app.covers import display_title, signed_cover_items
from app.layout import LayoutError
from app.models import Mapping
from app.photocraft import PhotoCraft, flatten
from app.cover_renderer import CoverRenderer
from app.templates import COVER_TEMPLATE_IDS
from scripts.case_workspace import case_workspace

TEMPLATES = COVER_TEMPLATE_IDS


def output_paths(root, template, doctor, title):
    safe = re.sub(r'[\\/:*?"<>|\r\n]', '', title)[:24].strip(' .')
    if not safe:
        raise ValueError('封面标题不能用于生成文件名。')
    for n in range(1, 10000):
        suffix = '' if n == 1 else f'_{n}'
        stem = f'{template}_{doctor}_{safe}{suffix}'
        paths = [root / f'{stem}.{ext}' for ext in ('jpg', 'psd')]
        if not any(p.exists() for p in paths):
            return paths
    raise FileExistsError('找不到可用的文件名。')


def render(items, output_dir, work_root=None):
    if not isinstance(items, list) or not 1 <= len(items) <= 20:
        raise ValueError('请提供 1 至 20 条封面。')
    root = Path(output_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    settings = Settings()
    start = time.perf_counter()
    results = []
    with case_workspace(root, '.cover-case-', work_root) as tmp:
        work = Path(tmp).resolve()
        staged = {}
        for i, item in enumerate(items):
            # Layer IDs are process-global in PhotoCraft. A fresh engine per
            # cover keeps the saved mappings valid; only template I/O is reused.
            with PhotoCraft(settings.values['engine_path'], work) as engine:
                if set(item) != {'template', 'title', 'doctor', 'affiliation', 'emphasis'}:
                    raise ValueError('每条须包含 template、title、doctor、affiliation、emphasis。')
                template = item['template']
                if template not in TEMPLATES:
                    raise ValueError('封面模板支持武侯或南昌。')
                if not all(isinstance(item[k], str) and item[k].strip() for k in ('title', 'doctor', 'affiliation')):
                    raise ValueError('封面标题、医生和署名不能为空。')
                title = display_title(item['title'].strip())
                if not title:
                    raise ValueError('封面标题去除标点后不能为空。')
                cover = {'title': item['title'].strip(), 'doctor': item['doctor'].strip(), 'affiliation': item['affiliation'].strip()}
                if template not in staged:
                    source = settings.root/'templates'/TEMPLATES[template]
                    mapping = Mapping.model_validate_json((source/'mapping.json').read_text(encoding='utf-8'))
                    input_psd = work / (TEMPLATES[template] + '.psd')
                    shutil.copyfile(source/'template.psd', input_psd)
                    staged[template] = mapping, input_psd
                mapping, input_psd = staged[template]
                folder = work/'jobs'/str(i)
                folder.mkdir(parents=True)
                bridge = CoverRenderer(engine, mapping, input_psd, cover, item['emphasis'])
                state = engine.call('doc_inspect')
                flat = list(flatten(state['layers']))
                visible = [d.name for d in mapping.video_cover.doctors if next(l for l in flat if l['id'] == d.layer_id)['visible']]
                if visible != [cover['doctor']]:
                    raise LayoutError('医生图层核验失败。')
                engine.call('doc_export', {'path': str(folder/'result.jpg'), 'quality': 95})
                engine.call('doc_export', {'path': str(folder/'reference.png')})
                engine.call('doc_export', {'path': str(folder/'result.psd')})
                reopened = engine.call('doc_open', {'path': str(folder/'result.psd')})
                try:
                    reread = engine.call('doc_inspect')
                    for key, value in bridge.values.items():
                        layer = next((l for l in flatten(reread['layers']) if l['name'] == 'PSD_STUDIO::'+key), None)
                        if not layer or layer.get('text', {}).get('text') != value:
                            raise LayoutError(f'PSD 文字回读失败：{key}')
                    engine.call('doc_export', {'path': str(folder/'readback.png')})
                    with Image.open(folder/'reference.png') as a, Image.open(folder/'readback.png') as b:
                        if max(ImageStat.Stat(ImageChops.difference(a.convert('RGB'), b.convert('RGB'))).mean) > 1.5:
                            raise LayoutError('PSD 回读画面与导出前不一致。')
                finally:
                    engine.call('doc_close', {'index': reopened['index']})
                    engine.call('doc_select', {'index': bridge.document_index})
                with Image.open(folder/'result.jpg') as im:
                    if im.format != 'JPEG' or im.size != (state['width'], state['height']):
                        raise LayoutError('JPG 格式或尺寸异常。')
                    im.verify()
                paths = output_paths(root, template, cover['doctor'], title)
                for source, target in zip((folder/'result.jpg', folder/'result.psd'), paths):
                    with source.open('rb') as src, target.open('xb') as dst:
                        shutil.copyfileobj(src, dst)
                results.append([str(p) for p in paths])
                engine.call('doc_close', {'index': bridge.document_index})
    return {'files': results, 'seconds': round(time.perf_counter()-start, 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', help='JSON 路径，或 - 表示标准输入')
    parser.add_argument('--signed-text', action='store_true', help='仅为可精确匹配的企微文字和署名在本机制作封面')
    parser.add_argument('--output', type=Path, default=Path(Settings().values['output_root']))
    parser.add_argument('--work-root', type=Path, help='在指定目录内创建新工作文件夹并保留，供机器人隔离任务与后续调整')
    args = parser.parse_args()
    data = sys.stdin.read() if args.spec == '-' else Path(args.spec).read_text(encoding='utf-8-sig')
    if args.signed_text:
        settings = Settings()
        options = {campus: Mapping.model_validate_json(
            (settings.root/'templates'/key/'mapping.json').read_text(encoding='utf-8')
        ).video_cover for campus, key in TEMPLATES.items()}
        items = signed_cover_items(data, options)
        if not items:
            print('{"matched":false}')
            return
        result = render(items, args.output, args.work_root)
        result.update(matched=True, items=items)
        if args.work_root:
            review = Path(tempfile.mkdtemp(prefix='cover-review-', dir=args.work_root))
            previews = []
            for i, (jpg, _) in enumerate(result['files'], 1):
                file = review / f'{i}.jpg'
                with Image.open(jpg) as image:
                    image.thumbnail((1080, 1440), Image.Resampling.LANCZOS)
                    image.convert('RGB').save(file, quality=92)
                previews.append(str(file.resolve()))
            result['previews'] = previews
    else:
        result = render(json.loads(data), args.output, args.work_root)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
