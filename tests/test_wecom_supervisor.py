import json
from pathlib import Path
import subprocess
import sys

from scripts.case_workspace import case_workspace
from scripts.wecom_worker import attach_job, kernel


def test_explicit_workspaces_keep_originals_and_do_not_collide(tmp_path):
    original=tmp_path/'original.txt';original.write_text('keep')
    with case_workspace(tmp_path,'.cover-case-',tmp_path/'work') as first:
        (first/'result.txt').write_text('result')
    with case_workspace(tmp_path,'.cover-case-',tmp_path/'work') as second:
        assert first!=second
        assert first.parent==second.parent==tmp_path/'work'
    assert (first/'result.txt').read_text()=='result'
    assert original.read_text()=='keep'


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
