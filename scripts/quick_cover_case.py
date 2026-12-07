"""Batch local PhotoCraft covers for Wuhou and the shared Xinzhigao template."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from threading import Event, Lock
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import Settings
from app.covers import display_title, signed_cover_items
from app.layout import LayoutError
from app.models import Mapping
from app.photocraft import PhotoCraft, flatten
from app.psd_verify import export_verified_psd
from app.cover_renderer import CoverRenderer, validate_cover
from app.templates import COVER_TEMPLATE_IDS
from scripts.case_workspace import case_workspace, publish_file

TEMPLATES = COVER_TEMPLATE_IDS


def output_paths(root, template, doctor, title, reserved=None):
    safe = re.sub(r'[\\/:*?"<>|\r\n]', '', title)[:24].strip(' .')
    if not safe:
        raise ValueError('封面标题不能用于生成文件名。')
    for n in range(1, 10000):
        suffix = '' if n == 1 else f'_{n}'
        stem = f'{template}_{doctor}_{safe}{suffix}'
        paths = [root / f'{stem}.{ext}' for ext in ('jpg', 'psd')]
        names = {os.path.normcase(p.name) for p in paths}
        if reserved is not None and not names.isdisjoint(reserved):
            continue
        if not any(os.path.lexists(p) for p in paths):
            if reserved is not None:
                reserved.update(names)
            return paths
    raise FileExistsError('找不到可用的文件名。')


def render_worker_count(workers, total):
    if workers is None:
        try:
            workers = int(os.environ.get('COVER_RENDER_WORKERS', '2'))
        except ValueError:
            workers = 2
        if workers < 1:
            workers = 2
    if type(workers) is not int or workers < 1:
        raise ValueError('封面渲染并发数须为正整数。')
    return min(workers, total, 3)


def render_cover(engine_path, work, folder, mapping, input_psd, cover, emphasis, failed):
    # Layer IDs are process-global in PhotoCraft. A fresh engine per cover
    # keeps the saved mappings valid; only the staged input is shared.
    with PhotoCraft(engine_path, work, cancel_event=failed) as engine:
        bridge = CoverRenderer(engine, mapping, input_psd, cover, emphasis)
        state = engine.call('doc_inspect')
        flat = {layer['id']: layer for layer in flatten(state['layers'])}
        portraits = {doctor.layer_id: flat[doctor.layer_id]['name'] for doctor in mapping.video_cover.doctors}
        visible = [layer_id for layer_id in portraits if flat[layer_id]['visible']]
        if visible != [bridge.doctor_layer_id]:
            raise LayoutError('医生图层核验失败。')
        engine.call('doc_export', {'path': str(folder/'result.jpg'), 'quality': 95})
        if failed.is_set():
            return

        def verify_text(reread):
            by_name = {layer['name']: layer for layer in flatten(reread['layers'])}
            for key, value in bridge.values.items():
                layer = by_name.get('PSD_STUDIO::'+key, {})
                if layer.get('text', {}).get('text') != value:
                    raise LayoutError(f'PSD 文字回读失败：{key}')
            visible = [name for name in portraits.values() if by_name.get(name, {}).get('visible')]
            if visible != [portraits[bridge.doctor_layer_id]]:
                raise LayoutError('PSD 医生照片回读核验失败。')

        export_verified_psd(engine, bridge.document_index, folder/'result.psd', verify_text)
        with Image.open(folder/'result.jpg') as im:
            if im.format != 'JPEG' or im.size != (state['width'], state['height']):
                raise LayoutError('JPG 格式或尺寸异常。')
            im.verify()
        engine.call('doc_close', {'index': bridge.document_index})


def render(items, output_dir, work_root=None, workers=None):
    if not isinstance(items, list) or not 1 <= len(items) <= 20:
        raise ValueError('请提供 1 至 20 条封面。')
    max_workers = render_worker_count(workers, len(items))
    root = Path(output_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    settings = Settings()
    start = time.perf_counter()
    with case_workspace(root, '.cover-case-', work_root) as tmp:
        work = Path(tmp).resolve()
        staged, planned, reserved = {}, [], set()
        for i, item in enumerate(items):
            if not isinstance(item, dict) or set(item) != {'template', 'title', 'doctor', 'affiliation', 'emphasis'}:
                raise ValueError('每条须包含 template、title、doctor、affiliation、emphasis。')
            template = item['template']
            if not isinstance(template, str) or template not in TEMPLATES:
                raise ValueError('封面模板支持武侯、南昌和南宁。')
            if not all(isinstance(item[k], str) and item[k].strip() for k in ('title', 'doctor', 'affiliation')):
                raise ValueError('封面标题、医生和署名不能为空。')
            cover = {key: item[key].strip() for key in ('title', 'doctor', 'affiliation')}
            cover['template'] = template
            title = display_title(cover['title'])
            if not title:
                raise ValueError('封面标题去除标点后不能为空。')
            template_id = TEMPLATES[template]
            if template_id not in staged:
                source = settings.root/'templates'/template_id
                mapping = Mapping.model_validate_json((source/'mapping.json').read_text(encoding='utf-8'))
                input_psd = work / (template_id + '.psd')
                shutil.copyfile(source/'template.psd', input_psd)
                staged[template_id] = mapping, input_psd
            mapping, input_psd = staged[template_id]
            emphasis = item['emphasis']
            validate_cover(mapping, cover, emphasis)
            folder = work/'jobs'/str(i)
            folder.mkdir(parents=True)
            paths = output_paths(root, template, cover['doctor'], title, reserved)
            planned.append((folder, mapping, input_psd, cover, emphasis, paths))

        failed, failure_lock = Event(), Lock()

        def render_one(index, job):
            if failed.is_set():
                return
            folder, mapping, input_psd, cover, emphasis, _ = job
            try:
                render_cover(settings.values['engine_path'], work, folder, mapping, input_psd, cover, emphasis, failed)
            except Exception as error:
                with failure_lock:
                    if failed.is_set():
                        return
                    failed.set()
                raise RuntimeError(f'第 {index+1} 张封面制作失败：{error}') from error

        if max_workers == 1:
            for index, job in enumerate(planned):
                render_one(index, job)
        else:
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = [pool.submit(render_one, index, job) for index, job in enumerate(planned)]
                try:
                    for future in as_completed(futures):
                        future.result()
                except BaseException:
                    failed.set()
                    for future in futures:
                        future.cancel()
                    raise

        # Publish only after every cover has passed JPG and PSD verification.
        results = []
        for folder, *_, paths in planned:
            for source, target in zip((folder/'result.jpg', folder/'result.psd'), paths):
                publish_file(source, target)
            results.append([str(p) for p in paths])
    return {'files': results, 'seconds': round(time.perf_counter()-start, 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', help='JSON 路径，或 - 表示标准输入')
    parser.add_argument('--signed-text', action='store_true', help='仅为可精确匹配的企微文字和署名在本机制作封面')
    parser.add_argument('--output', type=Path, default=Path(Settings().values['output_root']))
    parser.add_argument('--work-root', type=Path, help='在指定目录内创建新工作文件夹并保留，供机器人隔离任务与后续调整')
    parser.add_argument('--workers', type=int, help='并行渲染数，默认 2，最多 3；也可设置 COVER_RENDER_WORKERS')
    args = parser.parse_args()
    data = sys.stdin.read() if args.spec == '-' else Path(args.spec).read_text(encoding='utf-8-sig')
    if args.signed_text:
        settings = Settings()
        options = {key: Mapping.model_validate_json(
            (settings.root/'templates'/key/'mapping.json').read_text(encoding='utf-8')
        ).video_cover for key in dict.fromkeys(TEMPLATES.values())}
        items = signed_cover_items(data, {campus: options[key] for campus, key in TEMPLATES.items()})
        if not items:
            print('{"matched":false}')
            return
        result = render(items, args.output, args.work_root, args.workers)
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
        result = render(json.loads(data), args.output, args.work_root, args.workers)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
