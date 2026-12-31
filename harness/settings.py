"""Local, atomic extension settings. No credentials are read by the settings UI."""
import json
import os
import re
from threading import Lock
from urllib.parse import urlsplit

from .mcp import compact, discover
from .skills import SKILLS

MAX_CONFIG = 8 * 1024 * 1024
ENV_NAME = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]{0,127}")
SERVER_NAME = re.compile(r"[a-zA-Z0-9_-]{1,40}")


def _strings(items, count, validate):
    if not isinstance(items, list) or len(items) > count or not all(
            isinstance(item, str) and validate(item) for item in items):
        raise ValueError("Проверьте аргументы и имена переменных окружения.")
    return items


def parse_spec(raw):
    if not isinstance(raw, dict):
        raise ValueError("Укажите параметры подключения.")
    if raw.get("type") == "http":
        url = raw.get("url", "")
        if not isinstance(url, str) or not re.fullmatch(r"[!-~]{1,2048}", url) or any(c in url for c in "\\?#@"):
            raise ValueError("Укажите URL без логина, пароля, параметров и фрагмента.")
        parts = urlsplit(url)
        if not parts.hostname or parts.port == 0 or not (parts.scheme == "https" or
                (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1"))):
            raise ValueError("Нужен HTTPS или локальный HTTP.")
        key = raw.get("token_env", "")
        if not isinstance(key, str) or (key and not ENV_NAME.fullmatch(key)):
            raise ValueError("Укажите имя переменной с Bearer-токеном.")
        return dict(type="http", url=url, token_env=key)
    if raw.get("type") != "stdio":
        raise ValueError("Выберите транспорт MCP.")
    command = raw.get("command")
    if (not isinstance(command, str) or not command.strip() or not command.isprintable()
            or command.startswith(("\\", "//")) or len(command) > 512):
        raise ValueError("Укажите локальную программу без аргументов.")
    args = _strings(raw.get("args", []), 64, lambda s: len(s) <= 2048 and s.isprintable())
    env = _strings(raw.get("env", []), 16, ENV_NAME.fullmatch)
    return dict(type="stdio", command=command, args=args, env=env)


def _read(file):
    if file.stat().st_size > MAX_CONFIG:
        raise ValueError
    data = json.loads(file.read_text(encoding="utf-8"))
    modes, servers = data["modes"], data["servers"]
    if not isinstance(servers, dict) or not isinstance(modes, dict) or len(servers) > 16:
        raise ValueError
    if any(key not in SKILLS or value not in ("auto", "on", "off") for key, value in modes.items()):
        raise ValueError
    for key, entry in servers.items():
        if not SERVER_NAME.fullmatch(key) or type(entry["enabled"]) is not bool:
            raise ValueError
        if not isinstance(entry["tools"], dict) or not entry["tools"]:
            raise ValueError
        entry["spec"] = parse_spec(entry["spec"])
    return modes, servers


class Settings:
    def __init__(self, runs):
        self.file = runs / ".harness" / "settings.json"
        self.lock = Lock()
        self.modes, self.servers = {}, {}
        self.warning = ""
        try:
            if self.file.exists():
                self.modes, self.servers = _read(self.file)
        except (OSError, TypeError, KeyError, ValueError, RecursionError):
            self.warning = "Не удалось прочитать runs/.harness/settings.json. Проверьте файл и перезапустите приложение."

    def enabled(self):
        with self.lock:
            return {k: v for k, v in self.servers.items() if v["enabled"]}

    def active(self, key, entry):
        with self.lock:
            return self.servers.get(key) is entry and entry["enabled"]

    def _save(self, modes, servers):
        payload = compact(dict(modes=modes, servers=servers)).encode()
        if len(payload) > MAX_CONFIG or len(servers) > 16:
            raise ValueError("Лимит настроек — 16 серверов и 8 МиБ вместе со схемами.")
        self.file.parent.mkdir(exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, self.file)
        self.modes, self.servers = modes, servers

    def _view(self):
        skills = [dict(id=k, title=v.title, hint=v.hint, guide=v.guide, mode=self.modes.get(k, "auto"))
                  for k, v in SKILLS.items()]
        servers = [dict(id=k, enabled=v["enabled"], spec=v["spec"], tools=list(v["tools"]))
                   for k, v in self.servers.items()]
        return dict(skills=skills, servers=servers)

    def handle(self, body):
        if self.warning:
            raise ValueError(self.warning)
        op = body.get("op")
        key = body.get("id")
        if op == "connect":
            if not isinstance(key, str) or not SERVER_NAME.fullmatch(key):
                raise ValueError("Имя сервера — до 40 латинских букв, цифр, дефисов или подчёркиваний.")
            spec = parse_spec(body.get("spec"))
            with self.lock:
                old = self.servers.get(key)
                if old and body.get("replace") is not True:
                    raise ValueError("Имя уже занято. Откройте подключение для изменения.")
            tools = discover(spec)  # No lock held over I/O.
        with self.lock:
            if op == "view":
                return self._view()
            modes, servers = self.modes.copy(), self.servers.copy()
            if op == "skill" and key in SKILLS and body.get("mode") in ("auto", "on", "off"):
                modes[key] = body["mode"]
            elif op == "connect":
                if old is not servers.get(key):
                    raise ValueError("Настройки изменились. Откройте окно заново.")
                servers[key] = dict(spec=spec, tools=tools, enabled=True)
            elif op == "toggle" and key in servers and type(body.get("enabled")) is bool:
                servers[key] = dict(servers[key], enabled=body["enabled"])
            elif op == "remove" and key in servers:
                del servers[key]
            else:
                raise ValueError("Неизвестная настройка.")
            self._save(modes, servers)
            return self._view()
