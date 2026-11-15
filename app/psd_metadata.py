"""Read saved Photoshop layer identities from PSD metadata (no pixel decoding)."""
from pathlib import Path
import io
import struct


def psd_layer_records(path: Path) -> list[dict]:
    with Path(path).open('rb') as stream:
        def read(n):
            data = stream.read(n)
            if len(data) != n:
                raise ValueError('PSD 图层元数据不完整。')
            return data
        def uint():
            return struct.unpack('>I', read(4))[0]
        header = read(26)
        if header[:6] != b'8BPS\x00\x01':
            raise ValueError('仅支持标准 PSD 图层元数据。')
        for _ in range(2):
            stream.seek(uint(), 1)
        if not uint():
            return []
        if not uint():
            return []
        count = abs(struct.unpack('>h', read(2))[0])
        records = []
        for _ in range(count):
            bounds = struct.unpack('>iiii', read(16))
            channels = struct.unpack('>H', read(2))[0]
            read(channels * 6)
            blend = read(12)
            extra = io.BytesIO(read(uint()))
            for _ in range(2):
                size = struct.unpack('>I', extra.read(4))[0]
                extra.seek(size, 1)
            size = extra.read(1)[0]
            name = extra.read(size).decode('cp1252', errors='replace')
            extra.seek((-(size + 1)) % 4, 1)
            record = {'name': name, 'native_id': None, 'section': 0,
                      'visible': not bool(blend[10] & 2), 'bounds': bounds}
            while extra.tell() + 12 <= len(extra.getbuffer()):
                signature, key = extra.read(4), extra.read(4)
                if signature not in (b'8BIM', b'8B64'):
                    break
                size = struct.unpack('>I', extra.read(4))[0]
                data = extra.read(size)
                extra.seek(size % 2, 1)
                if key == b'lyid' and len(data) >= 4:
                    record['native_id'] = struct.unpack('>I', data[:4])[0]
                elif key in (b'lsct', b'lsdk') and len(data) >= 4:
                    record['section'] = struct.unpack('>I', data[:4])[0]
                elif key == b'luni' and len(data) >= 4:
                    length = struct.unpack('>I', data[:4])[0]
                    record['name'] = data[4:4 + length * 2].decode('utf-16-be')
            records.append(record)
        return records


def attach_native_ids(path: Path, layers: list[dict]) -> list[dict]:
    from .photocraft import flatten
    source = [r for r in reversed(psd_layer_records(path)) if r['section'] != 3]
    targets = list(flatten(layers))
    if len(source) != len(targets) or any(a['name'] != b['name'] for a, b in zip(source, targets)):
        raise ValueError('PSD 与 PhotoCraft 图层顺序不一致，不能安全转换原插件图层 ID。')
    for original, target in zip(source, targets):
        target['native_id'] = original['native_id']
    return targets
