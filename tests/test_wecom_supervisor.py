import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock
import uuid

import pytest

from scripts.case_workspace import case_workspace
from scripts.wecom_worker import attach_job, kernel
from scripts import start_wecom_desktop as desktop, wecom_worker as supervisor


def test_explicit_workspaces_keep_originals_and_do_not_collide(tmp_path):
    original=tmp_path/'original.txt';original.write_text('keep')
    with case_workspace(tmp_path,'.cover-case-',tmp_path/'work') as first:
        (first/'result.txt').write_text('result')
    with case_workspace(tmp_path,'.cover-case-',tmp_path/'work') as second:
        assert first!=second
        assert first.parent==second.parent==tmp_path/'work'
    assert (first/'result.txt').read_text()=='result'
    assert original.read_text()=='keep'


def test_interrupted_workspace_has_no_completion_marker(tmp_path):
    with pytest.raises(TimeoutError):
        with case_workspace(tmp_path,'.cover-case-',tmp_path/'work') as folder:
            (folder/'template.psd').write_bytes(b'work copy')
            raise TimeoutError('render timed out')
    assert (folder/'template.psd').read_bytes()==b'work copy'
    assert not (folder/'.render-completed').exists()


def test_windows_job_object_ends_worker_with_its_children():
    # Match production: assign the worker before it receives credentials/input.
    code=('import sys,subprocess,time;sys.stdin.read();'
          'p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"]);'
          'print(p.pid,flush=True);time.sleep(30)')
    child=subprocess.Popen([sys.executable,'-c',code],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    handle=None
    try:
        handle=attach_job(child);child.stdin.close()
        descendant=int(child.stdout.readline().strip())
        kernel.CloseHandle(handle);handle=None
        child.wait(timeout=10)
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',
            f'if (Get-Process -Id {descendant} -ErrorAction SilentlyContinue) {{ exit 1 }}'],
            capture_output=True,timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
        assert result.returncode==0
    finally:
        if handle:kernel.CloseHandle(handle)
        if child.poll() is None:child.kill()
        child.wait(timeout=10)


def test_worker_shutdown_escalates_to_kill_after_bounded_wait():
    child = Mock()
    child.wait.side_effect = [subprocess.TimeoutExpired('node',15),23]
    supervisor.wait_for_worker(child)
    assert [call.kwargs for call in child.wait.call_args_list] == [{'timeout':15},{'timeout':5}]
    child.kill.assert_called_once_with()


def test_stopped_health_write_retries_windows_sharing_and_keeps_replacement(tmp_path, monkeypatch):
    health = tmp_path/'wecom_health.json'
    initial = {'connected':True,'pending':0,'pid':123}
    health.write_text(json.dumps(initial),encoding='utf8')
    write = supervisor.write_json
    attempts = []
    def transient(file,data):
        attempts.append(file)
        if len(attempts) < 3:
            raise OSError(13,'sharing violation',None,32)
        write(file,data)
    monkeypatch.setattr(supervisor,'write_json',transient)
    monkeypatch.setattr(supervisor.time,'sleep',lambda _:None)
    supervisor.record_supervisor_stopped(health,replaced=True)
    assert len(attempts) == 3
    assert json.loads(health.read_text(encoding='utf8')) == {**initial,'connected':False,
        'supervisorStopped':True,'replacedByOtherConnection':True,'acceptingNewJobs':False}


def test_supervisor_health_sharing_failure_has_a_retry_limit(tmp_path, monkeypatch):
    health = tmp_path/'wecom_health.json'
    health.write_text('{"connected":true}',encoding='utf-8')
    write = Mock(side_effect=PermissionError('busy'))
    monkeypatch.setattr(supervisor,'write_json',write)
    monkeypatch.setattr(supervisor.time,'sleep',lambda _:None)
    supervisor.record_supervisor_stopped(health)
    assert write.call_count==5 and json.loads(health.read_text(encoding='utf8'))=={'connected':True}


def test_desktop_detects_live_supervisor_mutex_without_powershell(monkeypatch):
    name = 'Local\\MaterialBotWorkerFixture'+uuid.uuid4().hex
    handle = desktop.kernel.CreateMutexW(None, False, name)
    assert handle
    try:
        monkeypatch.setattr(desktop,'SUPERVISOR_MUTEX',name)
        fallback = Mock(side_effect=AssertionError('unexpected CIM query'))
        monkeypatch.setattr(desktop,'inspect_worker_process',fallback)
        assert desktop.is_running()
        fallback.assert_not_called()
    finally:
        desktop.kernel.CloseHandle(handle)


@pytest.mark.parametrize('health,fresh,alive,expected,fallback', [
    ({'pid':12,'connected':True},True,True,True,False),
    ({'pid':12,'connected':True},False,True,True,True),
    ({'pid':12},False,False,False,False),
    ({'pid':12,'supervisorStopped':True},True,True,False,False),
])
def test_desktop_uses_health_and_only_falls_back_when_worker_identity_is_uncertain(
        monkeypatch,health,fresh,alive,expected,fallback):
    monkeypatch.setattr(desktop,'SUPERVISOR_MUTEX','Local\\UnusedFixture'+uuid.uuid4().hex)
    monkeypatch.setattr(desktop,'read_health',lambda:(health,fresh))
    monkeypatch.setattr(desktop,'worker_pid_alive',lambda pid:alive)
    cim = Mock(return_value=True)
    monkeypatch.setattr(desktop,'inspect_worker_process',cim)
    assert desktop.is_running() is expected
    assert bool(cim.call_count) is fallback


def test_desktop_rotates_only_oversize_log_and_keeps_three_generations(tmp_path, monkeypatch):
    file = tmp_path/'wecom_desktop.log'
    monkeypatch.setattr(desktop,'LOG_LIMIT',10)
    file.write_bytes(b'small')
    desktop.rotate_log(file)
    assert file.read_bytes()==b'small'
    archived = [file.with_suffix(f'.{i}.log') for i in (1,2,3)]
    for path,value in zip(archived,(b'old 1',b'old 2',b'old 3')):
        path.write_bytes(value)
    file.write_bytes(b'01234567890')
    desktop.rotate_log(file)
    assert not file.exists()
    assert [path.read_bytes() for path in archived]==[b'01234567890',b'old 1',b'old 2']
