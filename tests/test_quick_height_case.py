import pytest
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageStat

from app.config import Settings
from app.photocraft import PhotoCraft, flatten
from app.templates import HEIGHT_TEMPLATE_IDS
from scripts.height_alignment import transformed_bounds

from scripts.quick_height_case import available_paths, render, validate_photo, with_height_fields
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


def test_linked_height_annotations_move_once_with_installed_photocraft(tmp_path):
    """Real engine regression: per-layer transforms used to move each pair twice."""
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
    result = render(spec, tmp_path / 'output')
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
