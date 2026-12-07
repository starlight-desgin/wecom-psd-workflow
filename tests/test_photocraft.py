import subprocess
import sys
from threading import Event, Timer
import time

import pytest

from app.photocraft import EngineError, PhotoCraft


def test_photocraft_drains_stderr_and_attaches_only_recent_safe_categories(tmp_path,monkeypatch):
    program = r'''
import json, sys
for line in sys.stdin:
    request = json.loads(line)
    if request['method'] == 'initialize':
        sys.stderr.write('permission denied ' + 'A'*150000 + '\n')
        for i in range(26):
            sys.stderr.write('private group text D:/private/source.jpg API_KEY=credential\n')
        sys.stderr.flush()
        print(json.dumps({'id': request['id'], 'result': {}}), flush=True)
    elif request['method'] == 'crash':
        sys.stderr.write('image thread panicked at a secret path\n')
        sys.stderr.flush()
        sys.exit(1)
'''
    popen = subprocess.Popen
    monkeypatch.setattr(subprocess,'Popen',lambda _, **kwargs: popen([sys.executable,'-u','-c',program],**kwargs))
    with PhotoCraft(sys.executable,tmp_path,timeout=3) as engine:
        with pytest.raises(EngineError,match='stderr（20 行）.*PANIC') as error:
            engine.rpc('crash',{})
    for private in ('D:/private','API_KEY','private group','credential','PERMISSION_DENIED'):
        assert private not in str(error.value)


def test_photocraft_batch_cancel_interrupts_pending_rpc_and_closes_child(tmp_path, monkeypatch):
    program = """
import json, sys, time
for line in sys.stdin:
    request = json.loads(line)
    if request['method'] == 'initialize':
        print(json.dumps({'id': request['id'], 'result': {}}), flush=True)
    elif request['method'] == 'stall':
        time.sleep(15)
"""
    popen = subprocess.Popen
    monkeypatch.setattr(subprocess,'Popen',lambda _, **kwargs:popen([sys.executable,'-u','-c',program],**kwargs))
    failed = Event()
    with PhotoCraft(sys.executable,tmp_path,timeout=10,cancel_event=failed) as engine:
        cancel = Timer(.2, failed.set)
        cancel.start()
        started = time.monotonic()
        try:
            with pytest.raises(EngineError, match='操作已取消'):
                engine.rpc('stall', {})
        finally:
            cancel.cancel()
            cancel.join()
        assert time.monotonic() - started < 3
    assert engine.process.poll() is not None
