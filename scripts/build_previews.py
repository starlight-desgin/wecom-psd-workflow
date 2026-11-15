"""Build ready-to-serve previews without opening PSDs or calling AI."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.previews import template_previews


def main():
    report = []
    for source in (ROOT / "data/templates").glob("*/preview.png"):
        previews = template_previews(source.parent)
        report.append({"template": source.parent.name, "original_bytes": source.stat().st_size,
                       "previews": {p.name: p.stat().st_size for p in previews}})
    print(json.dumps({"templates": report}, ensure_ascii=False))


if __name__ == "__main__":
    main()
