"""Reusable compressed display images; original artwork stays untouched."""
from __future__ import annotations

import os
import uuid
from pathlib import Path

from PIL import Image


def compressed_preview(source: Path, size: int) -> Path:
    destination = source.with_name(f"{source.stem}-{size}.webp")
    if destination.is_file() and destination.stat().st_mtime_ns >= source.stat().st_mtime_ns:
        return destination
    temporary = destination.with_name(f".{destination.stem}-{uuid.uuid4().hex}.tmp")
    try:
        with Image.open(source) as image:
            image.seek(0)
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
            image.thumbnail((size, size), Image.Resampling.LANCZOS)
            image.save(temporary, format="WEBP", quality=86, method=5)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def template_previews(folder: Path) -> list[Path]:
    source = folder / "preview.png"
    return [compressed_preview(source, size) for size in (320, 960)]
