"""Local render settings and Windows DPAPI used by the WeChat robot."""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import tempfile
from threading import RLock

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENGINE = ROOT / "tools" / "photocraft-cli.exe"
DEFAULT_OUTPUT = ROOT / "output"


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def dpapi(data: bytes, *, decrypt: bool = False) -> bytes:
    if os.name != "nt":
        raise RuntimeError("API Key 加密需要 Windows DPAPI，请在 Windows 上运行。")
    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_ubyte))]
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    if decrypt:
        success = crypt.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target))
    else:
        success = crypt.CryptProtectData(ctypes.byref(source), "PSD Studio", None, None, None, 1, ctypes.byref(target))
    if not success:
        raise RuntimeError("Windows 凭证加密/解密失败；请使用原 Windows 用户运行。")
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel = ctypes.WinDLL("kernel32")
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree(ctypes.cast(target.data, ctypes.c_void_p))


class Settings:
    def __init__(self, root: Path | None = None):
        self.root = (root or Path(os.environ.get("PSD_STUDIO_DATA", ROOT / "data"))).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        for name in ("templates", "logs"):
            (self.root / name).mkdir(exist_ok=True)
        self.lock = RLock()
        self.file = self.root / "settings.json"
        self.values = {"engine_path": str(DEFAULT_ENGINE), "output_root": str(DEFAULT_OUTPUT)}
        if self.file.exists():
            saved = json.loads(self.file.read_text(encoding="utf-8"))
            self.values.update({key: saved[key] for key in (*self.values, 'privacy_assets_dir') if key in saved})
        else:
            write_json(self.file, self.values)

    def save(self, **changes):
        with self.lock:
            self.values.update(changes)
            write_json(self.file, self.values)
