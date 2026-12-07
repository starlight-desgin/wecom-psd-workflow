"""Small JSON-lines MCP stdio client for the existing official PhotoCraft backend.

Every inspection/job owns its process. No network listener, global document, or
user's live PhotoCraft/Photoshop session is used.
"""
from __future__ import annotations

from collections import deque
import json
import queue
import re
import subprocess
import threading
import time
from pathlib import Path


class EngineError(RuntimeError):
    pass


STDERR_CATEGORIES = (
    ('PANIC', re.compile(rb'\bpanicked at\b|\bpanic:', re.I)),
    ('OUT_OF_MEMORY', re.compile(rb'out of memory|memory allocation.*failed', re.I)),
    ('ACCESS_VIOLATION', re.compile(rb'access violation|0xc0000005|segmentation fault', re.I)),
    ('PERMISSION_DENIED', re.compile(rb'access is denied|permission denied|\bEACCES\b', re.I)),
    ('INVALID_PSD', re.compile(rb'invalid psd|unsupported psd|failed to decode', re.I)),
    ('FILE_ERROR', re.compile(rb'no space left|cannot open|file not found|\bENOENT\b', re.I)),
)


def flatten(layers):
    for layer in layers:
        yield layer
        yield from flatten(layer.get("children", []))


class PhotoCraft:
    def __init__(self, executable: str, root: Path, timeout: float = 180, *, cancel_event=None):
        if not Path(executable).is_file():
            raise EngineError("未找到 PhotoCraft 后端，请检查本机配置的 engine_path。")
        self.timeout = timeout
        self.cancel_event = cancel_event
        self.counter = 0
        self.messages = queue.Queue()
        self.stderr_lines = deque(maxlen=20)
        self.stderr_lock = threading.Lock()
        self.process = subprocess.Popen(
            [executable, "mcp", "--automation-read-root", str(root.resolve()), "--automation-write-root", str(root.resolve())],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), bufsize=0)
        def reader():
            try:
                for line in self.process.stdout:
                    try:
                        self.messages.put(json.loads(line.decode("utf-8")))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
            finally:
                self.messages.put(None)
        self.reader = threading.Thread(target=reader, daemon=True)
        self.reader.start()
        self.stderr_reader = threading.Thread(target=self.read_stderr, daemon=True)
        self.stderr_reader.start()
        try:
            self.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "psd-studio", "version": "1.0"}})
            self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except Exception:
            self.close()
            raise

    def read_stderr(self):
        def append(line):
            if line.strip():
                with self.stderr_lock:
                    self.stderr_lines.append(line)

        pending = b''
        try:
            while chunk := self.process.stderr.read(4096):
                lines = (pending + chunk).split(b'\n')
                pending = lines.pop()[-4096:]
                for line in lines:
                    append(line[-4096:])
        except (OSError, ValueError):
            pass
        finally:
            append(pending)

    def engine_error(self, message, *, exited=False):
        if exited:
            self.stderr_reader.join(timeout=.2)
        with self.stderr_lock:
            tail = tuple(self.stderr_lines)
        if tail:
            # Never append engine text that may contain artwork, paths or settings.
            labels = dict.fromkeys(next((label for label, pattern in STDERR_CATEGORIES if pattern.search(line)),
                                       '已脱敏') for line in tail)
            message += f' 近期 stderr（{len(tail)} 行）：' + '、'.join(labels)
        return EngineError(message)

    def send(self, message):
        try:
            self.process.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
            self.process.stdin.flush()
        except OSError as error:
            raise self.engine_error('PhotoCraft 后端连接中断。', exited=self.process.poll() is not None) from error

    def read_message(self):
        if self.cancel_event is None:
            return self.messages.get(timeout=self.timeout)
        deadline = time.monotonic() + self.timeout
        while not self.cancel_event.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise queue.Empty
            try:
                return self.messages.get(timeout=min(remaining, .1))
            except queue.Empty:
                pass
        raise EngineError('PhotoCraft 操作已取消。')

    def rpc(self, method, params):
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise EngineError('PhotoCraft 操作已取消。')
        self.counter += 1
        request_id = self.counter
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            try:
                message = self.read_message()
            except queue.Empty as error:
                self.close()
                raise self.engine_error('PhotoCraft 操作超时，任务副本已保留。') from error
            if message is None:
                raise self.engine_error('PhotoCraft 后端已退出。', exited=True)
            if message.get("id") != request_id:
                continue
            if "error" in message:
                raise self.engine_error(str(message['error'].get('message', 'PhotoCraft 调用失败')))
            return message["result"]

    def call(self, name, arguments=None):
        result = self.rpc("tools/call", {"name": name, "arguments": arguments or {}})
        blocks = result.get("content", [])
        texts = [block.get("text", "") for block in blocks if block.get("type") == "text"]
        if result.get("isError"):
            raise self.engine_error('；'.join(texts)[:1500])
        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        if len(texts) == 1:
            try:
                return json.loads(texts[0])
            except json.JSONDecodeError:
                return texts[0]
        return texts

    def command(self, command, **params):
        return self.call("command_run", {"id": command, "params": params, "wait": True})

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        if self.stderr_reader is not threading.current_thread():
            self.stderr_reader.join(timeout=.5)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream:
                stream.close()
        if self.reader is not threading.current_thread():
            self.reader.join(timeout=2)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
