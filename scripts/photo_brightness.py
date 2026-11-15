"""Meter a child's face and gently lift midtones using local PhotoCraft.

Only PhotoCraft edits pixels. Pillow measures an engine-exported source preview,
so metering uses the same orientation and colour conversion as the placed layer.
The original file is never saved over and every render starts from that original.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageStat


TARGET_FACE_LUMA = 175
MAX_GAMMA = 1.5


def brightness_plan(preview: Path, photo: dict) -> dict:
    """Use the eye coordinates to meter face midtones, not the clothes/wall."""
    with Image.open(preview) as image:
        x0, y0, x1, y1 = photo['eyes']
        eye_width = x1 - x0
        box = (
            max(0, math.floor(x0 + .1 * eye_width)),
            max(0, math.floor(y0 - .25 * eye_width)),
            min(image.width, math.ceil(x1 - .1 * eye_width)),
            min(image.height, math.ceil(y1 + .4 * eye_width)),
        )
        face = image.crop(box).convert('RGBA')
        # Transparent pixels carry no exposure information.
        mask = face.getchannel('A').point(lambda alpha: 255 if alpha >= 128 else 0)
        stats = ImageStat.Stat(face.convert('L'), mask)
        if not stats.count[0]:
            raise ValueError('面部采样区域没有有效像素，请核对照片与眼部坐标。')
        luma = stats.median[0]
    gamma = 1.0
    if luma < TARGET_FACE_LUMA - 3:
        gamma = round(min(MAX_GAMMA, math.log(max(luma, 1) / 255) /
                         math.log(TARGET_FACE_LUMA / 255)), 3)
    return {'enabled': True, 'applied': gamma > 1, 'gamma': gamma,
            'face_luma_before': luma, 'target_face_luma': TARGET_FACE_LUMA,
            'face_bounds': list(box)}


def brighten_source(engine, photo: dict, preview: Path, *, enabled: bool = True) -> dict:
    """Adjust only the active source photo, before copying it into the template."""
    if not enabled:
        return {'enabled': False, 'applied': False, 'gamma': 1.0}
    engine.call('doc_export', {'path': str(preview)})
    plan = brightness_plan(preview, photo)
    if plan['applied']:
        # Keeping both input/output endpoints avoids clipping whites or lifting
        # absolute black. The bounded gamma protects already bright details.
        engine.command('image.adjustments.levels', inBlack=0, gamma=plan['gamma'],
                       inWhite=255, outBlack=0, outWhite=255)
    return plan
