"""Bridge tool requests to the sandboxed document in the current Coder Harness tab."""
from concurrent.futures import Future, TimeoutError
import base64
from threading import Lock
from time import monotonic
from uuid import uuid4
from urllib.parse import quote
from pathlib import Path

from page_tools import ASSETS


class PreviewBridge:
    def __init__(self):
        self.lock = Lock()
        self.pending = {}
        self.roots = {}

    def base(self, folder, target):
        key = uuid4().hex
        now = monotonic()
        with self.lock:
            self.roots = {k: v for k, v in self.roots.items() if now - v[1] < 3600}
            self.roots[key] = (folder, now)
        return f"/preview-assets/{key}/" + quote(target)

    def asset(self, key, name):
        with self.lock:
            entry = self.roots.get(key)
        if not entry or monotonic() - entry[1] >= 3600 or Path(name).suffix.lower() not in ASSETS - {".html", ".htm"}:
            raise ValueError("Ресурс недоступен.")
        file = entry[0].resolve(name)
        if not file.is_file() or file.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("Ресурс недоступен.")
        return file

    def ask(self, emit, request):
        token, result = uuid4().hex, Future()
        with self.lock:
            self.pending[token] = result
        try:
            emit({"preview_action": dict(request, token=token)})
            for _ in range(45):
                try:
                    return result.result(timeout=1)
                except TimeoutError:
                    emit({"waiting": True})
            raise ValueError("Страница не ответила. Проверь, открыта ли вкладка Coder Harness.")
        finally:
            with self.lock:
                self.pending.pop(token, None)

    def finish(self, token, data):
        with self.lock:
            result = self.pending.pop(token, None)
        if not result or not isinstance(data, dict):
            raise ValueError("Запрос страницы завершён.")
        result.set_result(data)


class EmbeddedBrowser:
    def __init__(self, folder, emit, bridge):
        self.folder, self.emit, self.bridge = folder, emit, bridge
        self.frame_count = 0
        self.session = None
        self.scale = 1
        self.clip = None

    def close(self):
        # The document belongs to the user and stays mounted after the answer.
        self.session = None

    def action(self, action, path=None, html=None, selector=None, x=None, y=None,
               delta=600, text="", to_x=None, to_y=None):
        self.clip = None
        if action not in ("open", "click", "fill", "scroll", "drag", "screenshot", "motion", "crop"):
            raise ValueError("Неизвестное действие браузера.")
        req = dict(action=action, selector=selector, x=x, y=y, to_x=to_x, to_y=to_y, delta=delta, text=text)
        if action == "open":
            if bool(path) == bool(html) or (path and not self.folder):
                raise ValueError("Укажи html или путь к HTML в рабочей папке.")
            if path:
                file = self.folder.resolve(path)
                if file.suffix.lower() not in (".html", ".htm"):
                    raise ValueError("Выбери HTML.")
                html = self.folder._bytes(file).decode("utf-8-sig")
                req["base"] = self.bridge.base(self.folder, file.relative_to(self.folder.root).as_posix())
            if not isinstance(html, str) or len(html.encode()) > 1024 * 1024:
                raise ValueError("Нужен HTML до 1 МиБ.")
            self.session = uuid4().hex
            req.update(html=html, path=path or "index.html")
        if not self.session:
            raise ValueError("Сначала открой страницу.")
        result = self.bridge.ask(self.emit, dict(req, session=self.session))
        if result.get("error"):
            raise ValueError(str(result["error"])[:300])
        image = result.get("image", "")
        if not isinstance(image, str) or not image.startswith("data:image/png;base64,"):
            raise ValueError("Не получен снимок страницы.")
        clip = result.get("clip")
        if isinstance(clip, str) and clip.startswith("data:video/webm;base64,"):
            try:
                data = base64.b64decode(clip.split(",", 1)[1], validate=True)
                # MediaRecorder can return an EBML header without any video clusters.
                if data.startswith(b"\x1aE\xdf\xa3") and b"\x1fC\xb6u" in data:
                    self.clip = clip
            except ValueError:
                pass
        self.viewport_size = {"width": int(result["width"]), "height": int(result["height"])}
        self.frame_count += 1
        self.geometry = str(result.get("geometry") or "")[:400]
        self.diagnostics = str(result.get("diagnostics") or "")[:1000]
        self.risks = str(result.get("risks") or "")[:750]
        self.errors = [str(e)[:200] for e in result.get("warnings", [])[:5]]
        if clip and not self.clip:
            self.errors.append("Запись повреждена. Доступен только снимок.")
        self.motion = str(result.get("motion") or "")[:300]
        notes = [self.risks, self.motion, result.get("description", ""), self.geometry, *self.errors]
        summary = "\n".join(str(s)[:2400] for s in notes if s)
        return summary, image
