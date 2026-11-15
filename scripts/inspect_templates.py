"""Inspect local PSD copies without modifying their source files."""
import json
import hashlib
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import Settings, write_json
from app.photocraft import PhotoCraft, flatten
from app.templates import inspect_template


def main():
    settings = Settings()
    for source in sorted((ROOT / '模板文件').glob('*.psd')):
        folder = ROOT / 'output/template-onboarding' / source.stem
        folder.mkdir(parents=True, exist_ok=True)
        if not (folder / 'inspection.json').exists() or not (folder / 'template.psd').is_file() or hashlib.sha256(source.read_bytes()).digest() != hashlib.sha256((folder/'template.psd').read_bytes()).digest():
            shutil.copyfile(source, folder / 'template.psd')
            document, warnings = inspect_template(settings, folder)
            write_json(folder / 'warnings.json', warnings)
        else:
            document = json.loads((folder / 'inspection.json').read_text(encoding='utf-8'))
        with PhotoCraft(settings.values['engine_path'], folder) as engine:
            engine.call('doc_open', {'path': str(folder / 'template.psd')})
            types = {str(layer['id']): engine.command('type.info', layer=layer['id'])
                     for layer in flatten(document['layers']) if layer['kind'] == 'Type'}
            write_json(folder / 'types.json', types)
        print(json.dumps({'file': source.name, 'size': [document['width'], document['height']],
            'layers': [{'id': l['id'], 'name': l['name'], 'kind': l['kind'],
                        'visible': l.get('visible'), 'bounds': l.get('bounds'),
                        'text': l.get('text', {}).get('text')}
                       for l in flatten(document['layers'])]}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
