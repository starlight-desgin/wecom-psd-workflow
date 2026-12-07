"""The production render entrypoints must not reintroduce the retired web app."""
import json
from pathlib import Path
import subprocess
import sys

def test_robot_entrypoints_do_not_load_web_database_or_deepseek():
    code = '''
import json, sys
import scripts.quick_cover_case, scripts.quick_height_case, scripts.privacy_photos
import scripts.import_templates, scripts.inspect_templates, scripts.wecom_worker
forbidden = {'fastapi', 'uvicorn', 'httpx', 'app.server', 'app.database', 'app.deepseek', 'app.processor'}
print(json.dumps(sorted(forbidden.intersection(sys.modules))))
'''
    result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, check=True, timeout=20)
    assert json.loads(result.stdout) == []


def test_large_design_documents_and_local_playwright_capture_are_ignored():
    ignore = Path(__file__).resolve().parents[1]/'.gitignore'
    patterns = {line.removesuffix('/') for line in ignore.read_text(encoding='utf-8').splitlines()}
    assert {'*.psd', '*.psb', '*.ai', '/模板文件/*', '.playwright-cli'} <= patterns
