"""Decode-check bot images without editing originals or trusting file extensions."""
import sys
import json
import warnings
from pathlib import Path
from PIL import Image

Image.MAX_IMAGE_PIXELS = 40_000_000
warnings.simplefilter('error', Image.DecompressionBombWarning)

def verify(paths):
    if not 1 <= len(paths) <= 20:
        raise ValueError('invalid count')
    sizes = []
    for raw in paths:
        file=Path(raw)
        if not file.is_file() or file.stat().st_size > 30*1024*1024:
            raise ValueError('invalid size')
        with Image.open(file) as image:
            # Phone JPEGs may contain MPO auxiliary pictures; use the primary
            # JPEG image while retaining the same size and full-decode checks.
            if image.format not in ('JPEG','PNG','MPO') or image.width*image.height>40_000_000:
                raise ValueError('invalid image')
            image.verify()
        with Image.open(file) as image:
            image.load()
            try:
                orientation = image.getexif().get(274, 1)
                if not isinstance(orientation, int) or not 1 <= orientation <= 8:
                    orientation = None
            except (ValueError, OSError, SyntaxError):
                orientation = None
            sizes.append({'size': list(image.size), 'orientation': orientation,
                          'uprightSize': list(image.size[::-1] if orientation in (5, 6, 7, 8) else image.size)})
    return sizes

if __name__=='__main__':
    with_sizes = sys.argv[1:2] == ['--sizes']
    try: sizes = verify(sys.argv[2:] if with_sizes else sys.argv[1:])
    except Exception:
        print('INVALID_IMAGE_DATA',file=sys.stderr);sys.exit(1)
    print(json.dumps(sizes) if with_sizes else 'OK')
