"""Small JSON-lines MCP stdio client for the existing official PhotoCraft backend.

Every inspection/job owns its process. No network listener, global document, or
user's live PhotoCraft/Photoshop session is used.
"""
from __future__ import annotations

import json
import queue
import subprocess
import threading
from pathlib import Path


class EngineError(RuntimeError):
    pass


def flatten(layers):
    for layer in layers:
        yield layer
        yield from flatten(layer.get("children", []))


class PhotoCraft:
    def __init__(self, executable: str, root: Path, timeout: float = 180):
        if not Path(executable).is_file():
            raise EngineError("未找到 PhotoCraft 后端，请检查本机配置的 engine_path。")
        self.timeout = timeout
        self.counter = 0
        self.messages = queue.Queue()
        self.process = subprocess.Popen(
            [executable, "mcp", "--automation-read-root", str(root.resolve()), "--automation-write-root", str(root.resolve())],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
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
        try:
            self.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "psd-studio", "version": "1.0"}})
            self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except Exception:
            self.close()
            raise

    def send(self, message):
        try:
            self.process.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
            self.process.stdin.flush()
        except (OSError, BrokenPipeError) as error:
            raise EngineError("PhotoCraft 后端连接中断。") from error

    def rpc(self, method, params):
        self.counter += 1
        request_id = self.counter
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            try:
                message = self.messages.get(timeout=self.timeout)
            except queue.Empty as error:
                self.close()
                raise EngineError("PhotoCraft 操作超时，任务副本已保留。") from error
            if message is None:
                raise EngineError("PhotoCraft 后端已退出。")
            if message.get("id") != request_id:
                continue
            if "error" in message:
                raise EngineError(str(message["error"].get("message", "PhotoCraft 调用失败")))
            return message["result"]

    def call(self, name, arguments=None):
        result = self.rpc("tools/call", {"name": name, "arguments": arguments or {}})
        blocks = result.get("content", [])
        texts = [block.get("text", "") for block in blocks if block.get("type") == "text"]
        if result.get("isError"):
            raise EngineError("; ".join(texts)[:1500])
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
        for stream in (self.process.stdin, self.process.stdout):
            if stream:
                stream.close()
        if self.reader is not threading.current_thread():
            self.reader.join(timeout=2)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
