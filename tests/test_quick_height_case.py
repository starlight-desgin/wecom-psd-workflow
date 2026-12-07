import errno
from filecmp import cmp
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageStat

from app.config import Settings
from app.photocraft import PhotoCraft, flatten
from app.templates import HEIGHT_TEMPLATE_IDS
from scripts.case_workspace import publish_file
from scripts.height_alignment import transformed_bounds

from scripts.quick_height_case import ROOT, available_paths, render, validate_photo, with_height_fields
from scripts.import_templates import qingyang_growth_rect


def example_photo():
    return {'head': [500, 600], 'feet': 1500, 'people': [300, 400, 900, 1550],
            'eyes': [440, 650, 560, 700]}


def test_local_height_fields_bind_each_coordinate_set_to_its_verified_photo():
    fields = {'template': '青羊', 'values': {'beforeHeightValue': '130.5'},
              'photos': {'before': {'path': 'original1'}, 'after': {'path': 'original2'}}}
    points = {k: dict(example_photo(), feetX=500) for k in ('before', 'after')}
    points['before']['additionalChildEyes'] = [[630, 630, 735, 672]]
    spec = with_height_fields(fields, points)
    assert spec['values'] == fields['values'] and spec['photos']['after']['path'] == 'original2'
    assert spec['photos']['before']['eyes'] == points['before']['eyes']
    assert spec['photos']['before']['additionalChildEyes'] == points['before']['additionalChildEyes']
    with pytest.raises(ValueError):
        with_height_fields(fields, {**points, 'before': {**points['before'], 'path': 'different'}})


def test_locked_height_fields_allow_precisely_the_prepared_photo_and_brightness(tmp_path):
    work = tmp_path/'work'
    work.mkdir()
    original = tmp_path/'input-1.jpg'
    original.write_bytes(b'original')
    processed = work/'prepared.jpg'
    processed.write_bytes(b'edited photo')
    fields = {'template':'西安', 'values':{'name':'小明'}, 'additionalPictureInstructions':'去掉医生',
              'photos':{'before':{'path':str(original)},'after':{'path':'input-2.jpg'}}}
    coords = {side:dict(example_photo(), feetX=500) for side in ('before','after')}
    coords['before']['preparedPath'] = processed.name
    checked = with_height_fields(fields, {**coords,'autoBrighten':False}, work)
    assert checked['photos']['before']['path'] == str(processed.resolve())
    assert checked['photos']['after']['path'] == 'input-2.jpg'
    assert checked['values'] == fields['values'] and checked['autoBrighten'] is False
    assert original.read_bytes() == b'original'
    for wrong in [str(original), '../input-1.jpg']:
        coords['before']['preparedPath'] = wrong
        with pytest.raises(ValueError,match='独立文件'):
            with_height_fields(fields,coords,work)
    linked = work/'linked.jpg'
    os.link(original,linked)
    coords['before']['preparedPath'] = linked.name
    with pytest.raises(ValueError,match='独立文件'):
        with_height_fields(fields,coords,work)
    with pytest.raises(ValueError,match='由原任务提供'):
        with_height_fields({**fields,'additionalPictureInstructions':None},coords,work)


@pytest.mark.parametrize('torso', [None,1370])
def test_check_layout_cli_uses_exif_and_cached_geometry_without_engine(tmp_path, torso):
    from app.config import write_json

    data = tmp_path/'data'
    template = data/'templates'/HEIGHT_TEMPLATE_IDS['西安']
    rect = {'x':0,'y':100,'width':500,'height':900}
    texts = [dict(key=f'{key}_height',label=key,layer_id=i,rect=rect) for i,key in enumerate(('before','after'),1)]
    photos = [dict(key=key,label=key,anchor_layer_id=2+i,annotation_line_id=4+i,rect=dict(rect,x=(i-1)*600))
              for i,key in enumerate(('before','after'),1)]
    write_json(template/'mapping.json', {'texts':texts,'photos':photos,'height_comparison':{
        'before_photo':'before','after_photo':'after','before_height_field':'before_height','after_height_field':'after_height'}})
    write_json(template/'inspection.json', {'width':1200,'height':1100,'layers':[
        *[{'id':i,'kind':'Type'} for i in (1,2)], *[{'id':i,'kind':'Shape','visible':True} for i in (3,4)],
        {'id':5,'bounds':[160,220,180,2]}, {'id':6,'bounds':[760,220,180,2]}]})
    write_json(data/'settings.json', {'engine_path':str(tmp_path/'engine-not-installed.exe')})
    upright = Image.new('RGB',(1500,1200),'white')
    upright.getexif()[274] = 6
    jpeg = tmp_path/'source.jpg'
    upright.save(jpeg,exif=upright.getexif())
    first = dict(path=str(jpeg), head=[600,550],feet=1300,feetX=600,people=[425,300,850,1480],eyes=[570,600,630,635])
    second = dict(path=str(jpeg), head=[600,650],feet=1500,feetX=600,people=[480,650,720,1500],eyes=[570,700,630,735])
    if torso is not None:
        first['protectedTorsoBottom'] = torso
    spec = {'template':'西安','values':dict(mainTitle='身高测试', resultTitle='记录', name='测试',
        ageLabel='复诊年龄', ageValue='10岁', beforeDateRaw='2025年1月1日', beforeHeightValue='140',
        afterDateRaw='2025年4月1日', afterHeightValue='140'), 'photos':{'before':first,'after':second}}
    output = tmp_path/'output'
    run = subprocess.run([sys.executable,'-X','utf8',str(ROOT/'scripts/quick_height_case.py'),'-',
                          '--check-layout','--compact','--output',str(output)],
                         input=json.dumps(spec), capture_output=True,encoding='utf-8',timeout=15,
                         env={**os.environ,'PSD_STUDIO_DATA':str(data)})
    answer = json.loads(run.stdout)
    assert not run.stderr and not output.exists() and not list(tmp_path.rglob('*.psd'))
    if torso is None:
        assert run.returncode == 0 and answer['status'] == 'completed'
        assert answer['photos']['before'] == {'width':1200,'height':1500}
        assert answer['alignment']['doctor_bottom_relaxed']
    else:
        assert run.returncode == 2 and answer['status'] == 'failed'
        assert answer['diagnostics']['conflicts'][0]['code'] == 'BASELINE_CONFLICT'


def test_qingyang_growth_area_follows_moved_ip_without_resizing_height():
    def document(left):
        return {'width': 1448, 'layers': [{'native_id': 1733, 'bounds': [left, 375, 135, 187]}]}
    before = qingyang_growth_rect(document(1043))
    after = qingyang_growth_rect(document(1156))
    assert before['x'] == after['x'] == 171
    assert before['height'] == after['height'] == 129
    assert after['x'] + after['width'] == 1156
    assert (after['x'] + after['width']/2) - (before['x'] + before['width']/2) == 56.5
    with pytest.raises(ValueError, match='IP'):
        qingyang_growth_rect({'width': 1448, 'layers': []})


def test_eye_rectangle_must_cover_head_center_and_be_near_face():
    validate_photo(example_photo(), 1280, 1707)
    bad = example_photo()
    bad['eyes'] = [440, 1100, 560, 1150]
    with pytest.raises(ValueError, match='眼部范围'):
        validate_photo(bad, 1280, 1707)
    bad['eyes'] = [550, 650, 620, 700]
    with pytest.raises(ValueError, match='眼部范围'):
        validate_photo(bad, 1280, 1707)


def test_existing_output_is_not_overwritten(tmp_path):
    existing = tmp_path / '高新_小明_正常版.jpg'
    existing.write_bytes(b'existing')
    paths = available_paths(tmp_path, '高新', '小明')
    assert [p.name for p in paths] == ['高新_小明_正常版_2.jpg', '高新_小明_隐私版_2.jpg', '高新_小明_可编辑_2.psd']
    assert existing.read_bytes() == b'existing'


@pytest.mark.skipif(os.name != 'nt', reason='Windows 的无覆盖同盘移动')
def test_publish_same_volume_preserves_file_identity_and_refuses_existing_target(tmp_path, monkeypatch):
    source, target = tmp_path/'staged.psd', tmp_path/'published.psd'
    source.write_bytes(b'product')
    original = source.stat()
    target.write_bytes(b'existing')
    monkeypatch.setattr(shutil,'copyfileobj',lambda *_:pytest.fail('同盘应直接移动'))
    with pytest.raises(FileExistsError):
        publish_file(source, target)
    assert target.read_bytes() == b'existing' and source.read_bytes() == b'product'
    target.unlink()
    publish_file(source, target)
    assert not source.exists() and target.read_bytes() == b'product'
    current = target.stat()
    assert os.path.samestat(original, current) and current.st_nlink == 1


def test_cross_volume_publish_falls_back_only_for_exdev_and_keeps_source(tmp_path, monkeypatch):
    source, target = tmp_path/'work.jpg', tmp_path/'output.jpg'
    source.write_bytes(b'product')

    def cross_device(_source, _target):
        raise OSError(errno.EXDEV,'cross-device move')

    monkeypatch.setattr(Path,'rename',cross_device)
    publish_file(source, target)
    assert target.read_bytes() == source.read_bytes() == b'product'
    assert source.stat().st_nlink == target.stat().st_nlink == 1
    source.write_bytes(b'new')
    with pytest.raises(FileExistsError):
        publish_file(source, target)
    assert target.read_bytes() == b'product'

    if os.name == 'nt':
        def denied(_source, _target):
            raise PermissionError(errno.EACCES,'permission denied')

        monkeypatch.setattr(Path,'rename',denied)
        with pytest.raises(PermissionError):
            publish_file(source, tmp_path/'other.jpg')
        assert not (tmp_path/'other.jpg').exists()


def test_failed_fallback_copy_removes_its_partial_target(tmp_path, monkeypatch):
    source, target = tmp_path/'staged.psd', tmp_path/'published.psd'
    source.write_bytes(b'product')

    def cross_device(_source, _target):
        raise OSError(errno.EXDEV,'cross-device move')

    def partial(_reader, writer):
        writer.write(b'partial')
        raise OSError(errno.ENOSPC,'disk full')

    monkeypatch.setattr(Path,'rename',cross_device)
    monkeypatch.setattr(shutil,'copyfileobj',partial)
    with pytest.raises(OSError) as error:
        publish_file(source, target)
    assert error.value.errno == errno.ENOSPC
    assert source.read_bytes() == b'product' and not target.exists()


def test_publish_rejects_hardlinked_source(tmp_path):
    source, linked, target = (tmp_path/name for name in ('staged.psd','linked.psd','output.psd'))
    source.write_bytes(b'product')
    os.link(source, linked)
    with pytest.raises(ValueError, match='独立文件'):
        publish_file(linked, target)
    assert source.read_bytes() == linked.read_bytes() == b'product' and not target.exists()


@pytest.mark.parametrize('extra', [None, [42], [[1, 2, 3]], [[10, 24, 5, 27]],
                                    [[1, 5, 1300, 80]], [[False, 2, 30, 80]]])
def test_rejects_invalid_additional_child_eye_rectangles(extra):
    with pytest.raises(ValueError, match='双眼'):
        validate_photo(dict(example_photo(), additionalChildEyes=extra), 1280, 1707)


@pytest.mark.parametrize('value', ['false', 0, 1, None, {}])
def test_auto_brighten_option_must_be_boolean(tmp_path, value):
    with pytest.raises(ValueError, match='autoBrighten'):
        render({'template': '高新', 'autoBrighten': value}, tmp_path)


@pytest.mark.parametrize('template', ['武侯', '西安'])
def test_templates_with_age_label_require_the_label(tmp_path, template):
    values = dict(mainTitle='标题', resultTitle='变化', name='小明', ageValue='10岁',
                  beforeDateRaw='2025年1月1日', beforeHeightValue='130',
                  afterDateRaw='2026年1月1日', afterHeightValue='140')
    with pytest.raises(ValueError, match='文字字段'):
        render({'template': template, 'values': values}, tmp_path)


@pytest.fixture
def synthetic_case(tmp_path):
    settings = Settings()
    template = settings.root / 'templates' / HEIGHT_TEMPLATE_IDS['西安'] / 'template.psd'
    if not Path(settings.values['engine_path']).is_file() or not template.is_file():
        pytest.skip('Requires the installed PhotoCraft engine and local 西安 template')
    tmp_path = tmp_path.resolve()
    source = tmp_path / 'synthetic.png'
    photo = dict(example_photo(), path=str(source), feetX=500)
    # The side figures represent children in the first photo and adults in the second.
    extra = [[625, 620, 695, 650], [720, 570, 800, 602]]
    pattern = Image.new('RGB', (1000, 1600), (180, 180, 180))
    draw = ImageDraw.Draw(pattern)
    for left, top, right, bottom in [photo['eyes'], *extra]:
        for x in range(left, right, 8):
            draw.rectangle((x, top, x+3, bottom-1), fill='black')
    pattern.save(source)
    spec = {'template': '西安', 'values': dict(
        mainTitle='身高对比测试', resultTitle='3个月长高3.3cm', name='测试',
        ageValue='7.7岁', ageLabel='复诊年龄', beforeDateRaw='2025年1月1日',
        beforeHeightValue='130·0', afterDateRaw='2025年4月1日', afterHeightValue='133.3'),
        'photos': {'before': dict(photo, additionalChildEyes=extra), 'after': photo}, 'autoBrighten': False}
    return settings, template, photo, extra, spec


def test_linked_height_annotations_move_once_with_installed_photocraft(tmp_path, synthetic_case):
    """Real engine regression: per-layer transforms used to move each pair twice."""
    settings, template, photo, extra, spec = synthetic_case
    work = tmp_path / 'work'
    result = render(spec, tmp_path / 'output', work)
    assert len(result['files']) == 3  # Includes normal/privacy JPGs and PSD readback validation.
    with Image.open(result['files'][0]) as normal, Image.open(result['files'][1]) as private:
        difference = ImageChops.difference(normal, private)
        for side, placed in enumerate(result['alignment']['photos']):
            for index, box in enumerate([photo['eyes'], *extra]):
                rect = tuple(round(v) for v in transformed_bounds(placed['matrix'], box))
                assert ImageStat.Stat(normal.crop(rect)).stddev[0] > 20
                change = ImageStat.Stat(difference.crop(rect)).mean[0]
                if side == 0 or index == 0:
                    assert change > 15
                else:
                    assert change == 0
    with PhotoCraft(settings.values['engine_path'], tmp_path) as engine:
        engine.call('doc_open', {'path': result['files'][2]})
        layers = {layer['name']: layer for layer in flatten(engine.call('doc_inspect')['layers'])}
        copy = [layer['text']['text'] for layer in layers.values() if layer.get('text')]
        assert '3个月长高3.3cm' in copy
        for value in ('7.7岁', '130·0', '133.3'):
            assert any(value in line for line in copy)
        for line, label in [('直线 1', 'before_top_height'), ('直线 1 拷贝', 'after_top_height')]:
            assert layers[line]['linkGroup']
            assert layers[line]['linkGroup'] == layers[label]['linkGroup']

    first, = work.iterdir()
    assert (first / '.render-completed').is_file()
    if os.name == 'nt':
        assert all(not (first/name).exists() for name in ('normal.jpg','private.jpg','editable.psd'))
    (first / 'template.psd').unlink()
    regenerated = render(spec, tmp_path / 'output', work)
    second, = set(work.iterdir()) - {first}
    assert cmp(template, second / 'template.psd', shallow=False)
    assert not (first / 'template.psd').exists()
    assert set(result['files']).isdisjoint(regenerated['files'])
    assert all(Path(file).stat().st_size > 0 for file in result['files'] + regenerated['files'])


def test_preview_only_cli_skips_psd_export_and_matches_both_full_jpgs(tmp_path, synthetic_case):
    _, _, _, _, spec = synthetic_case
    full = render(spec, tmp_path/'full')
    preview_work = tmp_path/'preview-work'
    output = tmp_path/'preview'
    run = subprocess.run([sys.executable,'-X','utf8',str(ROOT/'scripts/quick_height_case.py'),'-',
                          '--preview-only','--compact','--output',str(output),'--work-root',str(preview_work)],
                         input=json.dumps(spec), capture_output=True, encoding='utf-8', timeout=60, check=True)
    preview = json.loads(run.stdout)
    assert preview['preview_only'] is True and 'preview_only' not in full
    assert len(preview['files']) == 2 and len(full['files']) == 3
    assert [Path(path).name for path in preview['files']] == ['西安_测试_正常版.jpg','西安_测试_隐私版.jpg']
    assert all(cmp(jpg,final,shallow=False) for jpg,final in zip(preview['files'],full['files'][:2]))
    assert [file.name for file in preview_work.rglob('*.psd')] == ['template.psd']
    assert set(file.suffix for file in output.iterdir()) == {'.jpg'}
    assert not list(preview_work.rglob('readback.png'))
