from datetime import datetime, timedelta, timezone
import json
import os
import sys

import pytest

from app.config import write_json
from scripts import prune_archived_jobs as pruning


NOW = datetime(2026,11,27,tzinfo=timezone.utc)
PSD = b'8BPS\0\1delivered'
TEMPLATE = b'8BPS\0\1template'
JPG = b'\xff\xd8\xffdelivered'
ID = 'a'*64


def fixture(base, *, job_id=ID, status='completed', age=10):
    data = base/'data'
    job = data/'wecom_jobs'/job_id
    control = data/'wecom_control'/job_id
    root = base/'share'
    label = '任务_'+job_id[:12]
    archive = root/'PSD'/label/'asset.psd'
    jpg_receipt = root/'JPG'/label/'asset.jpg'
    output = job/'output'
    case = job/'work'/('height-case-'+'1'*32)
    cover = job/'work'/('cover-case-'+'2'*32)
    render_job = cover/'jobs'/'0'
    review = job/'work'/'cover-review-fixture'
    master = data/'templates'/('d'*32)/'template.psd'
    for folder in (archive.parent, jpg_receipt.parent, output, case, render_job, review, master.parent):
        folder.mkdir(parents=True,exist_ok=True)
    stale = [case/'template.psd',case/'editable.psd',case/'reference.png',case/'normal.jpg',
             cover/(master.parent.name+'.psd'),render_job/'result.psd',render_job/'readback.png',review/'1.jpg']
    for file in stale:
        file.write_bytes(TEMPLATE if file in (stale[0],stale[4]) else b'intermediate')
    retained = [job/'input-1.jpg',job/'request.txt',job/'message_sequence.json',case/'before.jpg',
                case/'other.psd', output/'asset.jpg', output/'unarchived.psd', jpg_receipt, master]
    for file in retained:
        file.write_bytes(TEMPLATE if file==master else JPG)
    archive.write_bytes(PSD)
    local = output/'asset.psd'
    local.write_bytes(PSD)
    write_json(control/'status.json',{'status':status,'updatedAt':(NOW-timedelta(days=age)).isoformat()})
    write_json(control/'archive.json',{'root':str(root),'psd':[str(archive)],'images':[str(jpg_receipt)],'verifiedAt':NOW.isoformat()})
    write_json(control/'delivery.json',{'fingerprints':[pruning.sha256(jpg_receipt)],'items':[{'status':'sent'}]})
    retained.extend((control/'status.json',control/'archive.json',control/'delivery.json',archive))
    return data,control,local,archive,stale,retained


def test_prune_cli_defaults_to_no_writes_and_apply_removes_only_verified_duplicates(tmp_path, monkeypatch, capsys):
    data, _, local, _, stale, retained = fixture(tmp_path)
    before = {file:file.read_bytes() for file in [local,*stale,*retained]}
    monkeypatch.setattr(pruning,'DATA',data)
    monkeypatch.setattr(sys,'argv',['prune_archived_jobs.py','--keep-days','0'])
    pruning.main()
    report = json.loads(capsys.readouterr().out)
    assert report['mode']=='dry-run' and report['work_files']==len(stale) and report['output_psd_files']==1
    assert {file:file.read_bytes() for file in before}==before
    report = pruning.prune(data,apply=True,now=NOW)
    assert report['mode']=='apply' and report['completed_eligible']==1 and report['work_files']==len(stale)
    assert report['output_psd_bytes']==len(PSD)
    assert all(not file.exists() for file in [local,*stale])
    assert not stale[-1].parent.exists()
    assert not stale[5].parent.parent.exists()
    assert {file:file.read_bytes() for file in retained}=={file:before[file] for file in retained}


@pytest.mark.parametrize('status,age', [('failed',10),('timed_out',10),('cancelled',10),('delivery_unknown',10),('completed',7)])
def test_prune_skips_non_successful_and_recent_tasks(tmp_path,status,age):
    data, _, local, _, stale, _ = fixture(tmp_path,status=status,age=age)
    report = pruning.prune(data,apply=True,now=NOW)
    assert report['completed_eligible']==0
    assert all(file.exists() for file in [local,*stale])


@pytest.mark.parametrize('reason', ['missing', 'digest', 'traversal', 'hardlink', 'access'])
def test_prune_requires_shared_psd_with_same_bytes_and_safe_path(tmp_path, monkeypatch, reason):
    data, control, local, archive, stale, _ = fixture(tmp_path)
    if reason=='missing':
        archive.unlink()
    if reason=='digest':
        archive.write_bytes(b'X'+PSD[1:])
    if reason=='traversal':
        record = json.loads((control/'archive.json').read_text(encoding='utf8'))
        record['psd'] = [str(archive.parent/'..'/archive.parent.name/archive.name)]
        write_json(control/'archive.json',record)
    if reason=='hardlink':
        archive.unlink()
        os.link(local,archive)
    if reason=='access':
        plain = pruning.plain
        def offline(file, **options):
            if file==archive:
                raise PermissionError('fixture')
            return plain(file,**options)
        monkeypatch.setattr(pruning,'plain',offline)
    report = pruning.prune(data,apply=True,now=NOW)
    assert report['work_files']==report['output_psd_files']==0
    assert all(file.exists() for file in [local,*stale])


def test_prune_retains_work_when_jpg_changed_and_protects_hardlinks_and_edited_templates(tmp_path):
    data, _, local, _, stale, _ = fixture(tmp_path)
    edited = stale[0]
    edited.write_bytes(b'X'+TEMPLATE[1:])
    linked = stale[1]
    linked.unlink()
    original = local.parent.parent/'input-1.jpg'
    os.link(original,linked)
    report = pruning.prune(data,apply=True,now=NOW)
    assert report['work_files']==len(stale)-2
    assert edited.is_file() and linked.is_file() and original.read_bytes()==JPG
    data, _, local, _, stale, _ = fixture(tmp_path/'second')
    (local.parent/'asset.jpg').write_bytes(b'\xff\xd8\xffmodified!')
    report = pruning.prune(data,apply=True,now=NOW)
    assert report['output_psd_files']==1 and report['work_files']==0
    assert all(file.exists() for file in stale)


def test_prune_rechecks_completion_state_after_hashing_and_before_unlinking(tmp_path,monkeypatch):
    data, control, local, archive, stale, _ = fixture(tmp_path)
    digest = pruning.sha256
    def hash_with_state_change(file):
        if file==archive:
            write_json(control/'status.json',{'status':'processing','updatedAt':NOW.isoformat()})
        return digest(file)
    monkeypatch.setattr(pruning,'sha256',hash_with_state_change)
    report = pruning.prune(data,apply=True,now=NOW)
    assert report['work_files']==report['output_psd_files']==0
    assert all(file.exists() for file in [local,*stale])
