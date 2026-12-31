"""Bounded JSON-RPC transports for user-configured MCP tools."""
from concurrent.futures import Future
from contextlib import suppress
from http.client import HTTPConnection, HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import shutil
import subprocess
from threading import Thread, Timer
from time import monotonic
from urllib.parse import urlsplit

import psutil

MAX_REPLY = 2 * 1024 * 1024
TIMEOUT = 45
BASE_ENV = "PATH PATHEXT SystemRoot WINDIR COMSPEC TEMP TMP USERPROFILE LOCALAPPDATA APPDATA HOME".split()


def _encode(message):
    return json.dumps(message, ensure_ascii=False, allow_nan=False).encode()


def _decode(data):
    if not data or len(data) > MAX_REPLY:
        raise ValueError("Нет ответа MCP или превышено 2 МиБ.")
    obj = json.loads(data.decode("utf-8"))
    if not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0":
        raise ValueError("Ожидался объект JSON-RPC 2.0.")
    return obj


def _environment(names):
    result = {}
    for name in names:
        if not os.environ.get(name):
            raise ValueError(f"Переменная {name} не задана для процесса Coder Harness.")
        result[name] = os.environ[name]
    return result


def launch_args(spec):
    command = spec["command"]
    if os.name == "nt" and command.lower() in ("npx", "npx.cmd"):
        # Use npm's JS entry point directly. Do not interpolate arguments in a shell.
        node = shutil.which("node.exe")
        cli = Path(node).parent / "node_modules/npm/bin/npx-cli.js" if node else None
        if not cli or not cli.is_file():
            raise ValueError("Не найден npx рядом с node.exe. Укажите node.exe и путь к скрипту.")
        return [node, str(cli), *spec["args"]]
    path = shutil.which(command)
    if not path or (os.name == "nt" and Path(path).suffix.lower() != ".exe"):
        raise ValueError("Укажите доступную программу, например python.exe, node.exe, npx или uvx.exe.")
    return [path, *spec["args"]]


class Stdio:
    def __init__(self, spec):
        env = {key: os.environ[key] for key in BASE_ENV if key in os.environ}
        env.update(_environment(spec["env"]))
        self.process = subprocess.Popen(
            launch_args(spec), env=env, cwd=Path.home(), shell=False,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def _send(self, obj):
        self.process.stdin.write(_encode(obj) + b"\n")
        self.process.stdin.flush()

    def exchange(self, message, version):
        self._send(message)
        if "id" not in message:
            return
        remaining = MAX_REPLY
        while remaining > 0:
            line = self.process.stdout.readline(remaining + 1)
            remaining -= len(line)
            if remaining < 0:
                break
            obj = _decode(line)
            if "method" not in obj and obj.get("id") == message["id"]:
                return obj
            if "id" in obj and "method" in obj:
                reply = {"jsonrpc": "2.0", "id": obj["id"]}
                if obj["method"] == "ping":
                    reply["result"] = {}
                else:
                    reply["error"] = {"code": -32601, "message": "Unsupported request"}
                self._send(reply)
        raise ValueError("Превышен лимит потока MCP.")

    def _stop_stalled(self):
        # Some launchers (including npx) keep a worker attached to both pipes.
        if self.process.poll() is not None:
            return
        with suppress(psutil.Error):
            for child in reversed(psutil.Process(self.process.pid).children(recursive=True)):
                with suppress(psutil.Error):
                    child.terminate()
        with suppress(OSError):
            self.process.kill()

    def close(self):
        # A stalled child may be holding up a write or a flush on another thread.
        watchdog = Timer(1, self._stop_stalled)
        watchdog.daemon = True
        watchdog.start()
        try:
            with suppress(OSError):
                self.process.stdin.close()
            self.process.wait(timeout=4)
        finally:
            watchdog.cancel()
            self.process.stdout.close()


def _stream(response, request_id):
    remaining, parts = MAX_REPLY, []
    deadline = monotonic() + TIMEOUT
    while remaining > 0 and monotonic() < deadline:
        line = response.readline(remaining + 1)
        if not line:
            break
        remaining -= len(line)
        if line.startswith(b"data:"):
            parts.append(line[5:].strip())
        elif not line.strip() and parts:
            data = b"\n".join(parts)
            parts.clear()
            if data:
                obj = _decode(data)
                if "method" not in obj and obj.get("id") == request_id:
                    return obj
    raise ValueError("Поток MCP завершился без результата или превышено 2 МиБ.")


class StreamableHTTP:
    def __init__(self, spec):
        self.url = urlsplit(spec["url"])
        self.headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if key := spec["token_env"]:
            self.headers["Authorization"] = "Bearer " + _environment([key])[key]

    def _connect(self, timeout):
        cls = HTTPSConnection if self.url.scheme == "https" else HTTPConnection
        return cls(self.url.hostname, self.url.port, timeout=timeout)

    def exchange(self, message, version):
        conn = self._connect(TIMEOUT)
        if version:
            self.headers["MCP-Protocol-Version"] = version
        try:
            conn.request("POST", self.url.path or "/", _encode(message), self.headers)
            with conn.getresponse() as response:
                if response.status not in (200, 202, 204):
                    raise ValueError(f"MCP вернул HTTP {response.status}. Проверьте адрес и авторизацию.")
                if not version and (session := response.getheader("Mcp-Session-Id")):
                    if len(session) > 1024 or not session.isascii() or not session.isprintable():
                        raise ValueError("Неверный идентификатор сессии MCP.")
                    self.headers["Mcp-Session-Id"] = session
                if "id" not in message:
                    return
                if response.headers.get_content_type() == "text/event-stream":
                    return _stream(response, message["id"])
                return _decode(response.read(MAX_REPLY + 1))
        finally:
            conn.close()

    def close(self):
        if "Mcp-Session-Id" in self.headers:
            conn = self._connect(2)
            try:
                conn.request("DELETE", self.url.path or "/", headers=self.headers)
                conn.getresponse().close()
            finally:
                conn.close()


def exchange(transport, message, version, deadline):
    """Bound total waiting time, including a blocked pipe or an endless SSE stream."""
    future = Future()

    def send():
        try:
            future.set_result(transport.exchange(message, version))
        except Exception as error:
            future.set_exception(error)

    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ValueError("Истекло время ожидания MCP.")
    Thread(target=send, daemon=True).start()
    try:
        return future.result(timeout=remaining)
    except TimeoutError:
        raise ValueError("Истекло время ожидания MCP. Проверьте результат до повтора.") from None
    except (OSError, HTTPException, UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("Сбой связи с MCP. Проверьте параметры подключения и формат JSON-RPC.") from None


def close(transport):
    with suppress(OSError, HTTPException, subprocess.TimeoutExpired):
        transport.close()
