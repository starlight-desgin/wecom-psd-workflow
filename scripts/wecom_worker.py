"""Single-instance supervisor. Credentials go to Node stdin, never its command line.

The Windows job object terminates the worker and its Codex children together.
This avoids orphan renderers running beside a recovered task after a crash.
"""
import ctypes
from ctypes import wintypes
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import dpapi, write_json

STOP = ROOT / 'data' / 'wecom_stop.request'
HEALTH = ROOT / 'data' / 'wecom_health.json'
SUPERVISOR_MUTEX = 'Local\\MaterialBotWorkerSupervisor'
kernel = ctypes.WinDLL('kernel32', use_last_error=True)
kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel.CreateMutexW.restype = wintypes.HANDLE
kernel.CloseHandle.argtypes = [wintypes.HANDLE]
kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
kernel.CreateJobObjectW.restype = wintypes.HANDLE
kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

class BasicLimits(ctypes.Structure):
    _fields_ = [('ProcessTime',ctypes.c_longlong),('JobTime',ctypes.c_longlong),
                ('Flags',wintypes.DWORD),('MinimumWorkingSet',ctypes.c_size_t),
                ('MaximumWorkingSet',ctypes.c_size_t),('ActiveProcessLimit',wintypes.DWORD),
                ('Affinity',ctypes.c_size_t),('PriorityClass',wintypes.DWORD),('SchedulingClass',wintypes.DWORD)]
class IOCounters(ctypes.Structure):
    _fields_ = [(name,ctypes.c_ulonglong) for name in ('ReadOperations','WriteOperations','OtherOperations','ReadBytes','WriteBytes','OtherBytes')]
class ExtendedLimits(ctypes.Structure):
    _fields_ = [('Basic',BasicLimits),('IO',IOCounters),('ProcessMemoryLimit',ctypes.c_size_t),
                ('JobMemoryLimit',ctypes.c_size_t),('PeakProcessMemory',ctypes.c_size_t),('PeakJobMemory',ctypes.c_size_t)]

def attach_job(child):
    job = kernel.CreateJobObjectW(None,None)
    if not job:
        raise OSError('无法创建子进程管理对象')
    limits = ExtendedLimits(); limits.Basic.Flags = 0x2000  # KILL_ON_JOB_CLOSE
    if not kernel.SetInformationJobObject(job,9,ctypes.byref(limits),ctypes.sizeof(limits)) or not kernel.AssignProcessToJobObject(job,wintypes.HANDLE(int(child._handle))):
        kernel.CloseHandle(job)
        raise OSError('无法隔离管理机器人子进程')
    return job

def wait_for_worker(child):
    try:
        child.wait(timeout=15)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=5)


def record_supervisor_stopped(file, *, replaced=False):
    for attempt in range(5):
        try:
            health = json.loads(file.read_text(encoding='utf-8'))
            if not isinstance(health, dict):
                return
            health.update(connected=False, acceptingNewJobs=False, supervisorStopped=True)
            if replaced:
                health['replacedByOtherConnection'] = True
            write_json(file, health)
            return
        except (OSError, ValueError) as error:
            busy = getattr(error, 'winerror', None) in (5, 32, 33) or isinstance(error, PermissionError)
            if not busy or attempt == 4:
                return
            time.sleep(.025 * 2**attempt)


def main():
    if '--status' in sys.argv:
        if HEALTH.exists():
            h=json.loads(HEALTH.read_text(encoding='utf8'))
            print(json.dumps(h,ensure_ascii=False,indent=2))
        else: print('未找到服务状态')
        return
    if '--stop' in sys.argv:
        STOP.touch(); print('已请求停止机器人服务'); return
    mutex=kernel.CreateMutexW(None,False,SUPERVISOR_MUTEX)
    if not mutex: raise OSError('无法创建服务实例锁')
    if ctypes.get_last_error()==183:
        kernel.CloseHandle(mutex); print('机器人服务已在运行'); return
    restart_times=[]
    replaced=False
    try:
        STOP.unlink(missing_ok=True)
        credentials=json.loads(dpapi((ROOT/'data/wecom_robot.dpapi').read_bytes(),decrypt=True))
        while not STOP.exists():
            child=subprocess.Popen(['node',str(ROOT/'scripts/wecom_bridge/worker.cjs')],
                stdin=subprocess.PIPE,text=True,encoding='utf8',cwd=ROOT,
                creationflags=subprocess.CREATE_NO_WINDOW)
            job=None
            try:
                # Node cannot connect or start Codex until this stdin is closed.
                job=attach_job(child)
                child.stdin.write(json.dumps(credentials));child.stdin.close()
                while child.poll() is None and not STOP.exists():time.sleep(.5)
            finally:
                if job:kernel.CloseHandle(job)
                elif child.poll() is None:child.terminate()
                wait_for_worker(child)
            replaced=child.returncode==23
            if STOP.exists() or child.returncode in (0,23):break
            now=time.monotonic();restart_times=[t for t in restart_times if now-t<600]
            restart_times.append(now)
            if len(restart_times)>5:
                print('短时间内多次退出，已停止自动重启，请检查错误日志',file=sys.stderr);break
            print('机器人进程意外退出，正在恢复已接收任务',flush=True)
            time.sleep(min(2**len(restart_times),30))
    finally:
        try:
            record_supervisor_stopped(HEALTH, replaced=replaced)
        finally:
            kernel.CloseHandle(mutex)

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.stderr.reconfigure(encoding='utf8')
    main()
