from pathlib import Path
from threading import Barrier, Event, Lock, current_thread, main_thread
from types import SimpleNamespace

import pytest

from scripts import quick_cover_case as cover
from app.models import VideoCover


def test_cover_export_does_not_overwrite_either_version(tmp_path):
    (tmp_path / '武侯_王娟_标题.psd').write_bytes(b'existing')
    jpg, psd = cover.output_paths(tmp_path, '武侯', '王娟', '标题')
    assert jpg.name == '武侯_王娟_标题_2.jpg'
    assert psd.name == '武侯_王娟_标题_2.psd'
    assert (tmp_path / '武侯_王娟_标题.psd').read_bytes() == b'existing'


@pytest.fixture
def template_staging(tmp_path, monkeypatch):
    for template_id in set(cover.TEMPLATES.values()):
        root = tmp_path/'data'/'templates'/template_id
        root.mkdir(parents=True)
        (root/'mapping.json').write_text('{}', encoding='utf-8')
        (root/'template.psd').write_bytes(template_id.encode('ascii'))
    settings = SimpleNamespace(root=tmp_path/'data', values={'engine_path':'fake-engine'})
    monkeypatch.setattr(cover, 'Settings', lambda:settings)
    mapping = SimpleNamespace(video_cover=VideoCover(
        hospital='测试医院', aliases=list(cover.TEMPLATES), doctor_group_id=4,
        doctors=[{'name':'测试医师', 'layer_id':5}],
    ))
    reads, copies = [], []

    def read_mapping(_):
        assert current_thread() is main_thread()
        reads.append(mapping)
        return mapping

    copyfile = cover.shutil.copyfile

    def copy_template(source, target):
        assert current_thread() is main_thread()
        copies.append(target)
        return copyfile(source, target)

    monkeypatch.setattr(cover.Mapping, 'model_validate_json', read_mapping)
    monkeypatch.setattr(cover.shutil, 'copyfile', copy_template)
    return reads, copies


def spec(**changes):
    return {'template':'武侯', 'doctor':'测试医师', 'affiliation':'测试医院',
            'title':'骨龄检查需要提前预约', 'emphasis':['骨龄'], **changes}


def test_parallel_covers_share_staged_input_and_publish_in_input_order(tmp_path, monkeypatch, template_staging):
    monkeypatch.delenv('COVER_RENDER_WORKERS', raising=False)
    reads, copies = template_staging
    first_two = Barrier(2)
    second_finished = Event()
    lock = Lock()
    active = peak = 0
    completed = []
    output = tmp_path/'output'

    def render_cover(_engine, _work, folder, _mapping, input_psd, item, _emphasis, _failed):
        nonlocal active, peak
        assert len(reads) == len(copies) == 2
        assert input_psd in copies and input_psd.is_file()
        index = int(folder.name)
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            if index < 2:
                first_two.wait(timeout=5)
            if index == 0:
                assert second_finished.wait(timeout=5)
            assert not list(output.glob('*.jpg'))
            for suffix in ('jpg','psd'):
                (folder/f'result.{suffix}').write_text(item['title'], encoding='utf-8')
        finally:
            with lock:
                active -= 1
                completed.append(index)
            if index == 1:
                second_finished.set()

    monkeypatch.setattr(cover, 'render_cover', render_cover)
    items = [spec(title='骨龄/检查需要提前预约'), spec(), spec(template='南昌')]
    result = cover.render(items, output, tmp_path/'work')
    assert peak == 2 and completed.index(1) < completed.index(0)
    assert [Path(jpg).stem for jpg, _ in result['files']] == [
        '武侯_测试医师_骨龄检查需要提前预约', '武侯_测试医师_骨龄检查需要提前预约_2',
        '南昌_测试医师_骨龄检查需要提前预约']
    for item, files in zip(items, result['files']):
        assert [Path(file).read_text(encoding='utf-8') for file in files] == [item['title']]*2
        assert all(Path(file).stat().st_nlink == 1 for file in files)


def test_shared_cover_stages_one_psd_and_keeps_campus_in_each_job(tmp_path, monkeypatch, template_staging):
    reads, copies = template_staging
    submitted = []

    def complete(_engine, _work, folder, _mapping, input_psd, item, _emphasis, _failed):
        submitted.append((input_psd, item['template']))
        for name in ('result.jpg', 'result.psd'):
            (folder/name).write_bytes(b'fixture')

    monkeypatch.setattr(cover, 'render_cover', complete)
    result = cover.render([spec(template='南宁'), spec(template='南昌')], tmp_path, workers=1)
    assert len(reads) == len(copies) == 1
    assert submitted == [(copies[0], '南宁'), (copies[0], '南昌')]
    assert [Path(jpg).name[:2] for jpg, _ in result['files']] == ['南宁', '南昌']


@pytest.mark.parametrize(('changes','message'), [
    ({'doctor':'未匹配的医生'}, '核对姓名'),
    ({'emphasis':['错误词语']}, '来自当前标题'),
])
def test_invalid_later_cover_prevents_all_engine_launches(tmp_path, monkeypatch, template_staging, changes, message):
    def unexpected(*_args):
        pytest.fail('启动引擎前应校验整批封面参数')

    monkeypatch.setattr(cover, 'render_cover', unexpected)
    with pytest.raises((ValueError, cover.LayoutError), match=message):
        cover.render([spec(), spec(**changes)], tmp_path/'output')


def test_cover_failure_stops_pending_items_and_publishes_no_partial_batch(tmp_path, monkeypatch, template_staging):
    first_two = Barrier(2)
    started = []

    def render_cover(_engine, _work, folder, _mapping, _input_psd, _item, _emphasis, failed):
        index = int(folder.name)
        started.append(index)
        first_two.wait(timeout=5)
        if index == 1:
            raise cover.LayoutError('PSD 回读校验失败')
        assert failed.wait(timeout=5)
        raise cover.LayoutError('同批引擎已取消')

    monkeypatch.setattr(cover, 'render_cover', render_cover)
    output, work = tmp_path/'output', tmp_path/'work'
    with pytest.raises(RuntimeError, match='第 2 张封面制作失败.*PSD 回读校验失败'):
        cover.render([spec() for _ in range(6)], output, work, workers=2)
    assert sorted(started) == [0,1]
    assert not list(output.iterdir())
    assert not list(work.rglob('.render-completed'))


def test_cover_worker_count_caps_parallelism_and_honors_explicit_override(monkeypatch):
    monkeypatch.delenv('COVER_RENDER_WORKERS', raising=False)
    assert cover.render_worker_count(None, 5) == 2
    assert cover.render_worker_count(None, 1) == 1
    monkeypatch.setenv('COVER_RENDER_WORKERS', '9')
    assert cover.render_worker_count(None, 5) == 3
    assert cover.render_worker_count(1, 5) == 1
    monkeypatch.setenv('COVER_RENDER_WORKERS', 'invalid')
    assert cover.render_worker_count(None, 5) == 2
    with pytest.raises(ValueError, match='正整数'):
        cover.render_worker_count(0, 2)
