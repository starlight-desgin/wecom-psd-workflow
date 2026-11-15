"""Launch one-time listener without exposing the secret in process arguments."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import dpapi

encrypted = ROOT / 'data' / 'wecom_robot.dpapi'
if not encrypted.exists():
    raise SystemExit('请先完成机器人配置。')
credentials = json.loads(dpapi(encrypted.read_bytes(), decrypt=True))
subprocess.run(['node', str(ROOT / 'scripts/wecom_bridge/bind.cjs')],
               input=json.dumps(credentials), text=True, cwd=ROOT, check=True)
