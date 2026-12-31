"""Serve the local chat and deliver metrics from the same streamed API used by tests."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from contextlib import suppress
from dataclasses import replace
from subprocess import TimeoutExpired
from threading import Lock
from uuid import uuid4
import json
import mimetypes
import re
import socket
import sqlite3
import sys
from time import monotonic
from urllib.parse import parse_qs, quote, unquote, urlsplit
import webbrowser

from artifacts import run_id, save_result
from access import RunControl, Approvals
from assistant_run import AssistantRun
from context_memory import compact_history
from work_folder import choose, Folder
from embedded_browser import PreviewBridge
from site_browser import Sites
from chat_generation import Generation
from client import request_json
from dialog_requests import REASONING_LEVELS, read_draft, reply_limit
from dialogs import DIALOG_ID, DialogConflict, DialogMissing, DialogStore
from jobs import LabJobs
from harness.settings import Settings
from page_tools import THREE_FILES
from results import records
from runtime import DEFAULT_PROFILE, PROJECT, PROFILE_OPTIONS, WORK_PORT, is_listening
from telemetry import HostActivity, ram_sample
from web_search import prepare_search, with_search


WEB_PORT = 8092
ASSETS = PROJECT / "web"
BODY_LIMIT = 36 * 1024 * 1024
DISCONNECTED = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)
DIALOG_PATH = re.compile(rf"/api/dialogs/({DIALOG_ID})")
CHANGE_PATH = re.compile(rf"/api/changes/({DIALOG_ID})")
SHOT_PATH = re.compile(rf"/api/shots/({DIALOG_ID})")
DIALOG_SETTINGS_PATH = re.compile(rf"/api/dialogs/({DIALOG_ID})/settings")
DELETE_DIALOG_PATH = re.compile(rf"/api/dialogs/({DIALOG_ID})/delete")
VERSION_PATH = re.compile(rf"/api/dialogs/({DIALOG_ID})/version")
ATTACHMENT_PATH = re.compile(rf"/api/dialogs/({DIALOG_ID})/attachments/([1-9][0-9]{{0,17}})")
CHAT_ARTIFACT_PATH = re.compile(r"/api/chat-artifacts/(\d{8}-\d{6}-\d{6})/(answer\.(?:txt|json|html))")
ANSWER_PATH = re.compile(r"/api/answer/(\d{8}-\d{6}-\d{6})/([a-z0-9-]+)/([a-z0-9-]+)\.txt")
PREVIEW_PATH = re.compile(r"/api/preview/(\d{8}-\d{6}-\d{6})/([a-z0-9-]+)/(sakura-[0-9]+)\.html")
PREVIEW_POLICY = ("sandbox allow-scripts; default-src 'none'; "
                  "script-src 'unsafe-inline' https://cdn.jsdelivr.net https://unpkg.com https://cdnjs.cloudflare.com; "
                  "style-src 'unsafe-inline'; img-src data: blob:; base-uri 'none'; form-action 'none'")


class LabServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, *, port=WEB_PORT, runs=None):
        super().__init__(("127.0.0.1", port), Handler)
        try:
            self.runs = runs if runs is not None else PROJECT / "runs"
            self.jobs = LabJobs(self.runs / "chat-engine")
            self.dialogs = DialogStore(self.runs / "dialogs.sqlite3")
            self.extensions = Settings(self.runs)
            self.pending_folders = {}
            self.views = {}
            self.controls = {}
            self.preview = PreviewBridge()
            self.sites = Sites()
            self.approvals = Approvals()
            self.host = HostActivity()
        except BaseException:
            self.server_close()
            raise

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def _allowed_host(self):
        port = self.server.server_port
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _send(self, status, kind, content, attachment=None, policy=None, *, public_module=False):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-DNS-Prefetch-Control", "off")
        if public_module:
            self.send_header("Access-Control-Allow-Origin", "*")
        if attachment:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(attachment, safe=""))
        if policy:
            self.send_header("Content-Security-Policy", policy)
        with suppress(*DISCONNECTED):
            self.end_headers()
            self.wfile.write(content)

    def _json(self, value, status=200):
        self._send(status, "application/json; charset=utf-8", json.dumps(value, ensure_ascii=False).encode())

    def do_GET(self):
        if not self._allowed_host():
            return self._json({"error": "Локальный адрес не распознан"}, 403)
        url = urlsplit(self.path)
        path = url.path
        if path == "/scene-check.js":
            return self._send(200, "text/javascript", (PROJECT / "scene_check.js").read_bytes())
        if match := re.fullmatch(r"/preview-assets/([a-f0-9]{32})/(.+)", path):
            try:
                file = self.server.preview.asset(match[1], unquote(match[2]))
                kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
                return self._send(200, kind, file.read_bytes(), policy="sandbox; default-src 'none'", public_module=True)
            except (OSError, ValueError):
                return self._json({"error": "Ресурс недоступен."}, 404)
        if match := re.fullmatch(r"/api/clips/([a-f0-9]{32})", path):
            try:
                return self._send(200, "video/webm", self.server.dialogs.clip(match[1]))
            except DialogMissing as error:
                return self._json({"error": str(error)}, 404)
        if path.startswith("/three-0.160.0/"):
            module = THREE_FILES.get(path.removeprefix("/three-0.160.0/"))
            if module and module.is_file():
                return self._send(200, "text/javascript", module.read_bytes(), public_module=True)
            return self._json({"error": "Модуль не найден"}, 404)
        if path == "/api/status":
            return self._status()
        if path == "/api/results":
            return self._json(records())
        if path == "/api/projects":
            try:
                return self._json(self.server.dialogs.projects())
            except sqlite3.Error:
                return self._json({"error": "Не удалось прочитать список проектов."}, 500)
        if path.startswith(("/api/dialogs", "/api/changes/", "/api/shots/")):
            return self._get_dialog(path, url.query)
        if match := CHAT_ARTIFACT_PATH.fullmatch(path):
            run, name = match.groups()
            file = self.server.runs / "chats" / run / name
            if file.is_file():
                return self._send(200, "application/octet-stream", file.read_bytes(), name)
        if match := ANSWER_PATH.fullmatch(path):
            run, profile, answer = match.groups()
            file = PROJECT / "runs" / run / profile / f"{answer}.txt"
            if profile in PROFILE_OPTIONS and file.is_file():
                return self._send(200, "text/plain; charset=utf-8", file.read_bytes(), file.name)
        if match := PREVIEW_PATH.fullmatch(path):
            run, profile, answer = match.groups()
            file = PROJECT / "runs" / run / profile / f"{answer}.html"
            if profile in PROFILE_OPTIONS and file.is_file():
                document = file.read_bytes()
                if url.query == "fps=1":
                    extension = b"<script>\n" + (ASSETS / "preview-fps.js").read_bytes() + b"\n</script>\n"
                    document = re.sub(rb"</body\s*>", lambda match: extension + match[0], document, count=1, flags=re.I)
                return self._send(200, "text/html; charset=utf-8", document, policy=PREVIEW_POLICY)
        file = ASSETS / ("index.html" if path == "/" else path.lstrip("/"))
        if file.resolve().parent != ASSETS or not file.is_file():
            return self._json({"error": "Файл не найден"}, 404)
        content_type = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        policy = "frame-src 'self' about:; frame-ancestors 'none'" if file.name == "index.html" else None
        self._send(200, content_type, file.read_bytes(), policy=policy)

    def _get_dialog(self, path, query_string):
        store = self.server.dialogs
        try:
            if path == "/api/dialogs":
                return self._json(store.list())
            if path == "/api/dialogs/search":
                params = parse_qs(query_string)
                query = params.get("q", [""])[0].strip()
                project = params.get("project", [None])[0]
                if not 1 <= len(query) <= 120 or (project and not re.fullmatch(DIALOG_ID, project)):
                    return self._json({"error": "Проверьте запрос для поиска по диалогам."}, 400)
                return self._json(store.search(query, project))
            if match := DIALOG_PATH.fullmatch(path):
                return self._json(store.get(match[1]))
            if match := CHANGE_PATH.fullmatch(path):
                return self._send(200, "application/json; charset=utf-8", store.change(match[1]))
            if match := SHOT_PATH.fullmatch(path):
                return self._send(200, "image/png", store.shot(match[1]))
            if match := ATTACHMENT_PATH.fullmatch(path):
                file = store.attachment(match[1], int(match[2]))
                if (query_string == "preview" and file.kind == "image"
                        and file.mime in {"image/png", "image/jpeg", "image/webp"}):
                    return self._send(200, file.mime, file.data, policy="sandbox; default-src 'none'")
                return self._send(200, "application/octet-stream", file.data, file.name)
        except DialogMissing as error:
            return self._json({"error": str(error)}, 404)
        except sqlite3.Error:
            return self._json({"error": "Не удалось прочитать локальное хранилище диалогов."}, 500)
        return self._json({"error": "Диалог не найден."}, 404)

    def _status(self):
        jobs = self.server.jobs
        state = jobs.state()
        try:
            port = jobs.chat_port()
            health = request_json(port, "/health", timeout=1.5)
            state.update(port=port, model=health.get("model"), connected=bool(health.get("loaded")),
                         max_context=health.get("max_context"))
        except (OSError, RuntimeError, ValueError):
            state["connected"] = False
        live = {}
        if state["connected"]:
            try:
                sample = request_json(port, "/status", timeout=1)
                if sample.get("busy"):
                    keys = ("tokens_per_s_mean", "prompt_tokens", "prompt_ms", "generated", "reused")
                    live = {key: sample.get(key) for key in keys}
            except (OSError, RuntimeError, ValueError):
                pass
        return self._json({**state, "tool_access": True, "run_control": True, "memory": ram_sample(), "hardware": self.server.host.sample(),
                           "inference": live, "production": is_listening(WORK_PORT),
                           "profiles": list(PROFILE_OPTIONS), "default_profile": DEFAULT_PROFILE})

    def _body_bytes(self):
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= BODY_LIMIT:
            raise ValueError("Пустой запрос или превышен лимит размера вложений")
        return self.rfile.read(length)

    def _body(self):
        payload = json.loads(self._body_bytes())
        if not isinstance(payload, dict):
            raise ValueError("Ожидался объект JSON")
        return payload

    def do_POST(self):
        origin = self.headers.get("Origin")
        if not self._allowed_host() or (origin and origin != f"http://{self.headers.get('Host')}"):
            return self._json({"error": "Запрос разрешён только из локального приложения"}, 403)
        path = urlsplit(self.path).path
        try:
            if path == "/api/dialogs/chat":
                draft = read_draft(self.headers.get("Content-Type", ""), self._body_bytes())
                if origin and self.headers.get("X-Qwen-Tools") != "1":
                    return self._json({"error": "Обновите вкладку Coder Harness для выбора режима доступа."}, 400)
                if not origin and (draft.access in ("auto", "full") or draft.web_auto):
                    return self._json({"error": "Выберите режим в Coder Harness."}, 403)
                token = draft.folder
                if token:
                    folder = self.server.pending_folders.get(token)
                    if not folder:
                        raise ValueError("Выберите папку заново.")
                    draft = replace(draft, folder=folder)
                return self._dialog_chat(draft, token=token)
            body = self._body()
            if path == "/api/extensions":
                if not origin or self.headers.get_content_type() != "application/json":
                    return self._json({"error": "Используйте настройки Coder Harness."}, 403)
                return self._json(self.server.extensions.handle(body))
            if path in ("/api/preview-result", "/api/file-preview"):
                if not origin or self.headers.get_content_type() != "application/json":
                    return self._json({"error": "Откройте Coder Harness."}, 403)
                if path == "/api/preview-result":
                    self.server.preview.finish(body.get("token"), body.get("result"))
                    return self._json({"ok": True})
                name, root, source = self.server.dialogs.preview(body.get("id"))
                folder = None
                if root and Path(name).suffix.lower() in (".html", ".htm"):
                    with suppress(OSError, ValueError):
                        folder = Folder(root)
                current = source is None
                if current:
                    if not root:
                        raise ValueError("Для старого ответа подключите исходную папку.")
                    folder = Folder(root)
                    source = folder._bytes(folder.resolve(name)).decode("utf-8-sig")
                base = self.server.preview.base(folder, name) if folder else None
                return self._json(dict(path=name, source=source, current=current, base=base))
            if path in ("/api/run-control", "/api/project-files", "/api/site"):
                if not origin or self.headers.get_content_type() != "application/json":
                    return self._json({"error": "Откройте Coder Harness."}, 403)
                if path == "/api/site":
                    return self._json(self.server.sites.act(body))
                if path == "/api/project-files":
                    return self._project_files(body)
                control = self.server.controls.get(body.get("token"))
                if not control:
                    raise ValueError("Запрос завершён. Отправьте сообщение ещё раз.")
                return self._json(control.change(body))
            if path == "/api/watch":
                if not origin or self.headers.get_content_type() != "application/json":
                    return self._json({"error": "Управление доступно только из Coder Harness."}, 403)
                browser = self.server.views.get(body.get("token"))
                if not browser:
                    return self._json({"error": "Проверка закрыта."}, 404)
                if body.get("close") is True:
                    browser.finished.set()
                else:
                    browser.interact(body.get("events"))
                return self._json({"ok": True})
            if path == "/api/approval":
                if not origin or self.headers.get_content_type() != "application/json":
                    return self._json({"error": "Подтвердите действие в Coder Harness."}, 403)
                if not isinstance(body.get("token"), str) or type(body.get("allow")) is not bool:
                    raise ValueError("Некорректное подтверждение.")
                self.server.approvals.decide(body["token"], body["allow"])
                return self._json({"ok": True})
            if path == "/api/folder":
                if not origin or self.headers.get_content_type() != "application/json":
                    return self._json({"error": "Выберите папку в Coder Harness."}, 403)
                return self._folder(body)
            if path == "/api/projects":
                name = body.get("name")
                if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64 or not name.strip().isprintable():
                    raise ValueError("Введите название проекта длиной до 64 символов.")
                return self._json(self.server.dialogs.create_project(name.strip()), 201)
            if match := DELETE_DIALOG_PATH.fullmatch(path):
                if not origin or self.headers.get_content_type() != "application/json":
                    return self._json({"error": "Подтвердите удаление в Coder Harness."}, 403)
                revision = body.get("revision")
                if type(revision) is not int or revision < 0:
                    raise ValueError("Неверная версия чата.")
                self.server.dialogs.delete(match[1], revision)
                return self._json({"deleted": match[1]})
            if match := VERSION_PATH.fullmatch(path):
                revision, turn_id, version = (body.get(key) for key in ("revision", "turn", "version"))
                if (type(revision) is not int or revision < 0 or
                        any(type(n) is not int or not 0 < n < 2**63 for n in (turn_id, version))):
                    raise ValueError("Неверная версия ответа.")
                self.server.dialogs.select_version(match[1], revision, turn_id, version)
                return self._json(self.server.dialogs.get(match[1]))
            if match := DIALOG_SETTINGS_PATH.fullmatch(path):
                revision = body.get("revision")
                effort = body.get("reasoning_effort")
                if type(revision) is not int or revision < 0 or effort not in REASONING_LEVELS:
                    raise ValueError("Неверные настройки диалога.")
                return self._json(self.server.dialogs.set_effort(match[1], revision, effort))
            if path == "/api/chat":
                return self._chat(body)
            if path == "/api/engine/start":
                self.server.jobs.start("chat", [body.get("profile")])
            elif path == "/api/engine/stop":
                self.server.jobs.stop_chat()
            elif path == "/api/benchmark":
                profiles = body.get("profiles")
                if not isinstance(profiles, list) or not all(isinstance(p, str) for p in profiles):
                    raise ValueError("Выберите профили для сравнения")
                self.server.jobs.start("benchmark", list(dict.fromkeys(profiles)), include_vision=body.get("vision") is True)
            else:
                return self._json({"error": "Действие недоступно"}, 404)
            self._json({"ok": True})
        except DialogConflict as error:
            self._json({"error": str(error)}, 409)
        except DialogMissing as error:
            self._json({"error": str(error)}, 404)
        except sqlite3.Error:
            self._json({"error": "Не удалось записать локальное хранилище диалогов."}, 500)
        except (OSError, RuntimeError, ValueError, TypeError, TimeoutExpired) as error:
            self._json({"error": str(error)}, 400)

    def _project_files(self, body):
        store = self.server.dialogs
        if body.get("dialog"):
            info = next((d for d in store.list() if d["id"] == body["dialog"]), None)
            if not info:
                raise ValueError("Диалог не найден.")
            root, project = info["folder"], info["project_id"]
        else:
            project = body.get("project")
            token = body.get("folder")
            root = self.server.pending_folders.get(token, "") if token is not None else None
        if root is None and project:
            root = next((p["folder"] for p in store.projects() if p["id"] == project), None)
        if not root:
            raise ValueError("Подключите рабочую папку через кнопку под сообщением.")
        folder = Folder(root)
        path = body.get("path", ".")
        if body.get("open") is True:
            file = folder.resolve(path)
            if not file.is_file():
                raise ValueError("Выберите файл.")
            name = file.relative_to(folder.root).as_posix()
            source = folder._bytes(file).decode("utf-8-sig")
            return self._json(dict(path=name, source=source, current=True, base=self.server.preview.base(folder, name)))
        return self._json({"entries": folder.entries(path), "root": folder.root.name})

    def _folder(self, body):
        action, scope, key = (body.get(k) for k in ("action", "scope", "id"))
        if action not in ("choose", "remove", "inherit") or scope not in ("chat", "project"):
            raise ValueError("Проверьте параметры папки.")
        folder = None if action == "inherit" or scope == "project" else ""
        if action == "choose":
            folder = choose()
            if not folder:
                return self._json({"cancelled": True})
        if scope == "chat" and not key:
            token = folder
            if folder:
                token = uuid4().hex
                self.server.pending_folders[token] = folder
            return self._json({"folder": folder, "token": token})
        if not isinstance(key, str) or not re.fullmatch(DIALOG_ID, key):
            raise ValueError("Выберите проект или чат.")
        return self._json(self.server.dialogs.set_folder(scope, key, body.get("revision"), folder))

    def _chat(self, body):
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ValueError("Добавьте текст или вложение")
        limit = reply_limit(body)
        port = self.server.jobs.chat_port()
        limit = self._generation_limit(limit, self._context_capacity(port))
        generation = Generation(port, messages, limit, body.get("continuation") is True)
        sent_header = False
        try:
            with generation.connect() as connection:
                self._stream_header()
                sent_header = True
                for event in generation.events(connection):
                    if "text" in event:
                        self._event(event)
            answer, metrics = generation.finish()
            saved = self._save_answer(answer, metrics)
            self._event(saved)
        except DISCONNECTED:
            return
        except (OSError, RuntimeError, ValueError) as error:
            if not sent_header:
                raise
            self._event({"error": str(error)})

    def _dialog_chat(self, draft, token=None):
        started = monotonic()
        port = self.server.jobs.chat_port()
        store = self.server.dialogs
        turn = store.begin(draft)
        if token:
            self.server.pending_folders.pop(token, None)
        generation = None
        view = None
        access = RunControl(self.server.approvals, self._event, draft)
        if not turn.continuation and self.headers.get("Origin"):
            self.server.controls[access.token] = access
        interactive = self.headers.get("X-Qwen-Interactive") == "1" and bool(self.headers.get("Origin"))
        try:
            self._stream_header()
            self._event({"control": access.token if access.token in self.server.controls else None,
                         "dialog": turn.dialog, "turn": turn.id, "attachments": turn.attachments,
                         "created_at": turn.created_at, "effort": turn.effort})
            health = request_json(port, "/health", timeout=3)
            capacity = health.get("max_context")
            limit = self._generation_limit(draft.limit, capacity)
            compact = compact_history(store, turn, port, capacity, draft.limit, self._event)
            messages = store.messages(turn)
            workspace = store.working_folder(turn)
            project_notes = store.project_notes(turn, workspace)
            embedded = self.server.preview if self.headers.get("X-Qwen-Preview") == "1" and self.headers.get("Origin") else None
            search = turn.search
            prompt = messages[-3]["content"] if turn.improve else draft.prompt
            if isinstance(prompt, list):
                prompt = "\n".join(part["text"] for part in prompt if part.get("type") == "text")
            web_enabled = draft.web_search and not turn.continuation
            if web_enabled and draft.search_query:
                search = prepare_search(port, prompt, draft.search_query, self._event, access)
            while True:
                generation = AssistantRun(port, with_search(messages, search), limit, turn,
                                          workspace, health.get("images"), capacity, self._event,
                                          compact, prompt, access=access,
                                          project_notes=project_notes,
                                          extensions=self.server.extensions if self.headers.get("Origin") else None,
                                          web_enabled=web_enabled, sources=search, manual=bool(draft.search_query),
                                          live_browser=self.headers.get("X-Qwen-Live") == "1",
                                          save_shot=lambda image: store.save_shot(turn, image),
                                          preview=embedded, save_preview=store.save_preview,
                                          save_clip=lambda clip: store.save_clip(turn, clip),
                                          save_change=lambda key, hunks: store.save_change(turn, key, hunks))
                try:
                    keep = not embedded and interactive and self.headers.get("X-Qwen-Live") == "1"
                    answer, metrics = generation.run(store.checkpoint, keep_browser=keep)
                    if keep:
                        view = generation.browser
                    break
                except RuntimeError as error:
                    # A media prompt may cost more than estimated. Never replay side effects.
                    if compact or generation.requests or generation.actions or "context window" not in str(error).lower():
                        raise
                    compact = compact_history(store, turn, port, capacity, draft.limit, self._event, force=True)
                    if not compact:
                        raise
                    messages = store.messages(turn)
            if turn.improve:
                if not answer.strip():
                    raise ValueError("Qwen не вернул текст. Исходная версия сохранена.")
                metrics["improved_from"] = turn.parent_version
            if search and not web_enabled:
                metrics["web_search"] = search
            metrics.update(elapsed_ms=round((monotonic() - started) * 1000), context_limit=capacity)
            saved = self._save_answer(answer, metrics)
            store.finish(turn, answer, metrics, saved["run"], saved["html"], generation.reasoning)
        except DISCONNECTED:
            if view:
                view.close()
            self._interrupt(turn, generation, started, "stopped")
            return
        except Exception as error:
            if view:
                view.close()
            self._interrupt(turn, generation, started, "failed")
            message = "Не удалось сохранить ответ." if isinstance(error, sqlite3.Error) else str(error)
            if "context window" in message.lower():
                message = "Текущая задача не помещается в окно модели. Сократите вход или лимит ответа."
            self._send_terminal({"error": message})
            return
        finally:
            self.server.controls.pop(access.token, None)
        if not view:
            return self._send_terminal(saved)
        # Commit and release the dialog before accepting input. Never persist the control token.
        key = uuid4().hex
        try:
            if not view.tools.cast:
                return self._send_terminal(saved)
            self.server.views[key] = view
            self._event({**saved, "watch": key})
            while not view.finished.wait(2) and view.tools.cast:
                self._event({"watch_ping": True})  # Detect closed tabs even on a static page.
        except DISCONNECTED:
            pass
        finally:
            self.server.views.pop(key, None)
            view.close()

    @staticmethod
    def _context_capacity(port):
        try:
            return request_json(port, "/health", timeout=1.5).get("max_context")
        except (OSError, RuntimeError, ValueError):
            return None

    @staticmethod
    def _generation_limit(limit, capacity):
        # Basalt interprets zero as the space remaining after preparing the prompt.
        return 0 if capacity and limit >= capacity else limit

    def _interrupt(self, turn, generation, started, status):
        metrics = generation.partial_metrics() if generation else {}
        metrics["elapsed_ms"] = round((monotonic() - started) * 1000)
        self.server.dialogs.interrupt(
            turn, generation.answer if generation else "", status,
            reasoning=generation.reasoning if generation else "", metrics=metrics,
        )

    def _save_answer(self, answer, metrics):
        run = run_id()
        destination = self.server.runs / "chats" / run
        html = save_result(destination, "answer", answer, metrics)
        return {"metrics": metrics, "run": run, "html": html, "saved": str(destination / "answer.txt")}

    def _stream_header(self):
        self.stream_lock = Lock()
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _send_terminal(self, value):
        try:
            self._event(value)
        except DISCONNECTED:
            pass

    def _event(self, value):
        event = b"data: " + json.dumps(value, ensure_ascii=False).encode() + b"\n\n"
        # Browser and generation threads share one SSE stream. Never interleave JSON.
        with self.stream_lock:
            self.wfile.write(event)
            self.wfile.flush()


if __name__ == "__main__":
    if "--open" in sys.argv[1:] and is_listening(WEB_PORT):
        webbrowser.open(f"http://127.0.0.1:{WEB_PORT}")
        sys.exit(0)
    with LabServer() as server:
        print(f"Coder Harness: http://127.0.0.1:{WEB_PORT}", flush=True)
        if "--open" in sys.argv[1:]:
            webbrowser.open(f"http://127.0.0.1:{WEB_PORT}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            worker = server.jobs.thread
            if worker and server.jobs.state()["mode"] == "chat":
                server.jobs.stop_chat()
                worker.join(timeout=20)
