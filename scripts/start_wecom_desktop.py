"""Desktop launcher: reuse an existing worker or start it, then open Codex."""
import ctypes
from ctypes import wintypes
import os
import json
import subprocess
import sys
import time
from pathlib import Path
from tkinter import Tk, messagebox

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / 'scripts' / 'wecom_bridge' / 'worker.cjs'
PYTHON = ROOT / '.venv' / 'Scripts' / 'python.exe'
LOG = ROOT / 'data' / 'wecom_desktop.log'
ERROR = ROOT / 'data' / 'wecom_desktop_error.log'
APP = r'shell:AppsFolder\OpenAI.Codex_2p2nqsd0c76g0!App'
kernel = ctypes.WinDLL('kernel32', use_last_error=True)
kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel.CreateMutexW.restype = wintypes.HANDLE
kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel.WaitForSingleObject.restype = wintypes.DWORD
kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
kernel.CloseHandle.argtypes = [wintypes.HANDLE]

def inform(title, text, error=False):
    window = Tk(); window.withdraw(); window.attributes('-topmost', True)
    (messagebox.showerror if error else messagebox.showinfo)(title, text, parent=window)
    window.destroy()

def is_running():
    env = os.environ.copy(); env['MATERIAL_BOT_WORKER'] = str(WORKER)
    command = "$p=Get-CimInstance Win32_Process -Filter \"Name='node.exe'\"; if ($p | Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf($env:MATERIAL_BOT_WORKER,[StringComparison]::OrdinalIgnoreCase) -ge 0 }) { 'yes' }"
    result = subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],
                            env=env, capture_output=True, text=True, timeout=20,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError('无法检查机器人进程，请检查系统权限')
    return result.stdout.strip() == 'yes'

def main():
    if not PYTHON.is_file() or not WORKER.is_file() or not (ROOT/'data'/'wecom_robot.dpapi').is_file() or not (ROOT/'data'/'wecom_test_group.json').is_file():
        raise RuntimeError('机器人程序或配置不完整，请检查项目目录')
    mutex = kernel.CreateMutexW(None, False, 'Local\\MaterialBotDesktopLauncher')
    if not mutex: raise RuntimeError('无法创建启动锁')
    try:
        if kernel.WaitForSingleObject(mutex, 15000) not in (0, 0x80):
            raise RuntimeError('启动程序正忙，请稍后再试')
        try:
            running = is_running()
            status = '机器人服务已在运行。'
            if running:
                health_file=ROOT/'data'/'wecom_health.json'
                if health_file.exists():
                    health=json.loads(health_file.read_text(encoding='utf8'))
                    if time.time()-health_file.stat().st_mtime>90 or not health.get('connected'):
                        status='机器人进程仍在运行，但连接尚未确认，请检查服务状态。'
                    else:
                        status='机器人已连接企业微信，待处理任务：'+str(health.get('pending',0))+'。'
            if not running:
                LOG.parent.mkdir(parents=True, exist_ok=True)
                pos = LOG.stat().st_size if LOG.exists() else 0
                with LOG.open('ab') as out, ERROR.open('ab') as err:
                    child = subprocess.Popen([str(PYTHON),'-u',str(ROOT/'scripts'/'wecom_worker.py')],
                                             cwd=ROOT, stdout=out, stderr=err,
                                             creationflags=subprocess.CREATE_NO_WINDOW)
                status = '服务已启动，正在连接企业微信；请稍后查看群内响应。'
                for _ in range(40):
                    if child.poll() is not None: raise RuntimeError('机器人服务启动失败，请检查 data/wecom_desktop_error.log')
                    if LOG.exists():
                        with LOG.open('rb') as stream:
                            stream.seek(pos)
                            if '已连接测试群机器人'.encode('utf-8') in stream.read():
                                status = '机器人服务已连接企业微信。'; break
                    time.sleep(.25)
            subprocess.Popen(['explorer.exe', APP])
            inform('素材处理机器人', status + '\nCodex 已打开。')
        finally:
            kernel.ReleaseMutex(mutex)
    finally:
        kernel.CloseHandle(mutex)

if __name__ == '__main__':
    try: main()
    except Exception as exc: inform('启动失败', str(exc), error=True); sys.exit(1)
