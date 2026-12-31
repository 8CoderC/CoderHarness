"""A short-lived, network-intercepted Chromium session for a local page."""
import base64
from contextlib import suppress
from pathlib import Path
from time import monotonic
from urllib.parse import quote, unquote, urlsplit

ORIGIN = "https://qwen-preview.invalid"
THREE = Path(__file__).resolve().parent / "vendor" / "three-0.160.0"
THREE_FILES = {name: THREE / name for name in (
    "build/three.module.js", "build/three.module.min.js", "build/three.min.js",
    "examples/jsm/controls/OrbitControls.js",
)}
THREE_FILES.update({p.relative_to(THREE).as_posix(): p for p in (THREE / "examples/jsm").rglob("*.js")})
THREE_URLS = {
    origin + name: file
    for origin in ("https://unpkg.com/three@0.160.0/", "https://cdn.jsdelivr.net/npm/three@0.160.0/")
    for name, file in THREE_FILES.items()
}
ASSETS = {".css", ".js", ".mjs", ".png", ".gif", ".jpeg", ".jpg", ".webp", ".svg",
          ".ico", ".woff", ".woff2", ".ttf", ".json", ".html", ".htm"}
POLICY = ("default-src 'none'; script-src 'self' 'unsafe-inline' https://unpkg.com https://cdn.jsdelivr.net; "
          "style-src 'self' 'unsafe-inline'; "
          "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; base-uri 'none'; "
          "form-action 'none'; frame-src 'none'; sandbox allow-scripts allow-same-origin")


class PageTools:
    def __init__(self, folder, emit=None, *, live=False):
        self.emit = emit
        self.folder = folder
        self.errors = []
        self.frame_count = 0
        self.live = live
        self.cast = self.pointer = None
        self.driver = self.browser = self.page = None

    @property
    def viewport_size(self):
        return self.page.viewport_size

    def close(self):
        self.cast = None
        try:
            if self.browser:
                self.browser.close()
        finally:
            if self.driver:
                self.driver.stop()

    def _route(self, route):
        request = route.request
        url = urlsplit(request.url)
        # Fulfill pinned modules from disk. Never forward an intercepted request.
        if request.method == "GET" and request.resource_type == "script" and request.url in THREE_URLS:
            return route.fulfill(path=THREE_URLS[request.url], content_type="text/javascript",
                                 headers={"Access-Control-Allow-Origin": "*"})
        if request.method != "GET" or not request.url.startswith(ORIGIN + "/"):
            return route.abort()
        name = unquote(url.path[1:])
        headers = {"Content-Security-Policy": POLICY, "X-DNS-Prefetch-Control": "off"}
        if name == self.target:
            return route.fulfill(body=self.source, content_type="text/html; charset=utf-8", headers=headers)
        if self.target_file and Path(name).suffix.lower() in ASSETS:
            try:
                file = self.folder.resolve(name)
                if file.is_file() and file.stat().st_size <= 8 * 1024 * 1024:
                    return route.fulfill(path=file, headers=headers)
            except (ValueError, OSError):
                pass
        return route.abort()

    def _open(self, path, html):
        if bool(path) == bool(html) or (path and not self.folder):
            raise ValueError("Укажи html или путь к HTML в рабочей папке.")
        if path:
            file = self.folder.resolve(path)
            if file.suffix.lower() not in (".html", ".htm"):
                raise ValueError("Выбери HTML.")
            self.source = self.folder._bytes(file).decode("utf-8")
            self.target = file.relative_to(self.folder.root).as_posix()
        else:
            self.source, self.target = html, "index.html"
        self.target_file = bool(path)
        if self.browser is None:
            from playwright.sync_api import sync_playwright, Error
            self.driver = sync_playwright().start()
            for channel in ("chrome", "msedge"):
                try:
                    self.browser = self.driver.chromium.launch(
                        headless=True, channel=channel, chromium_sandbox=True, timeout=12000,
                        args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
                              "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
                    break
                except Error:
                    if channel == "msedge":
                        raise RuntimeError("Не удалось запустить Chrome или Edge.")
        if self.page:
            self.cast = None
            self.page.context.close()
            self.page = None
        self.errors.clear()
        self.scale = 1
        context = self.browser.new_context(service_workers="block", accept_downloads=False)
        context.add_init_script(path=Path(__file__).with_name("scene_check.js"))
        context.route("**/*", self._route)
        context.route_web_socket("**/*", lambda ws: ws.close())
        self.page = context.new_page()
        context.on("page", lambda page: page.close())
        self.page.on("pageerror", lambda error: self.errors.append(str(error)[:250]) if len(self.errors) < 5 else None)
        self.page.on("requestfailed", self._failed)
        self.page.set_default_timeout(4000)
        self.page.goto(ORIGIN + "/" + quote(self.target), wait_until="domcontentloaded")
        if self.live:
            self._start_cast()

    def _start_cast(self):
        # Stream Chromium's own composited surface, including WebGL and animations.
        # This channel never adds frames to the model input or the snapshot history.
        from playwright.sync_api import Error
        next_frame = 0
        target = self.target

        def receive(frame):
            nonlocal next_frame
            if self.cast is not session:
                return
            try:
                session.send("Page.screencastFrameAck", {"sessionId": frame["sessionId"]})
                now = monotonic()
                if now >= next_frame and self.cast is session:
                    next_frame = now + 1 / 25
                    self.emit({"live_frame": {"image": "data:image/jpeg;base64," + frame["data"],
                                              "path": target, "box": self.pointer, **self.page.viewport_size}})
            except (Error, OSError):
                self.cast = None

        try:
            session = self.page.context.new_cdp_session(self.page)
            self.cast = session
            session.on("Page.screencastFrame", receive)
            session.send("Page.startScreencast", {"format": "jpeg", "quality": 92})
        except Error:
            # Ordinary screenshots still work on browsers without screencasting.
            self.cast = None

    def _failed(self, request):
        if len(self.errors) < 5 and request.resource_type in ("script", "stylesheet", "image", "fetch", "xhr"):
            self.errors.append("Ресурс недоступен: " + request.url[:200])

    def _frame(self, action, selector, box=None, before=False, delta=None, gesture=None):
        image = self.page.screenshot(type="png")
        url = "data:image/png;base64," + base64.b64encode(image).decode()
        if self.emit:
            self.emit({"frame": {"image": url, "operation": action, "path": self.target,
                                 "selector": str(selector or "")[:180], "box": box, "before": before,
                                 "delta": delta, "gesture": gesture, **self.page.viewport_size}})
        self.frame_count += 1
        return url

    def action(self, action, path=None, html=None, selector=None, x=None, y=None, delta=600, text="",
               to_x=None, to_y=None):
        gesture = None
        if action == "open":
            self._open(path, html)
        elif not self.page:
            raise ValueError("Сначала открой страницу.")
        elif action in ("click", "fill"):
            if selector:
                target = self.page.locator("css=" + selector).first
                target.scroll_into_view_if_needed()
                self._frame(action, selector, target.bounding_box(), before=True)
                if action == "click":
                    target.click()
                else:
                    target.fill(text)
            elif action == "click" and type(x) is int and type(y) is int:
                self._frame(action, None, {"x": x, "y": y, "width": 0, "height": 0}, before=True)
                self.page.mouse.click(x, y)
            else:
                raise ValueError("Укажи CSS-селектор или координаты клика.")
        elif action == "drag":
            size = self.page.viewport_size
            if not all(type(v) is int and 0 <= v < size[axis] for v, axis in
                       ((x, "width"), (y, "height"), (to_x, "width"), (to_y, "height"))):
                raise ValueError(f"Нужны x, y, to_x, to_y в пределах {size}.")
            gesture = f"({x}, {y}) → ({to_x}, {to_y})"
            self._frame(action, None, {"x": x, "y": y, "width": 0, "height": 0}, before=True, gesture=gesture)
            mouse = self.page.mouse
            mouse.move(x, y)
            mouse.down()
            try:
                if self.cast:
                    # Pace real pointer events so the renderer has time to show the orbit.
                    start = monotonic()
                    for step in range(1, 31):
                        fraction = step / 30
                        px = round(x + (to_x - x) * fraction)
                        py = round(y + (to_y - y) * fraction)
                        self.pointer = {"x": px, "y": py, "width": 0, "height": 0}
                        mouse.move(px, py)
                        remaining = start + .85 * fraction - monotonic()
                        if remaining > 0:
                            self.page.wait_for_timeout(remaining * 1000)
                else:
                    mouse.move(to_x, to_y, steps=16)
            finally:
                self.pointer = None
                mouse.up()
        elif action == "scroll":
            if x is not None and y is not None:
                self.page.mouse.move(x, y)
            else:
                size = self.page.viewport_size
                self.page.mouse.move(size["width"] // 2, size["height"] // 2)
            self.page.mouse.wheel(0, delta)
        elif action != "screenshot":
            raise ValueError("Неизвестное действие.")
        self.page.wait_for_timeout(350)
        image = self._frame(action, selector, delta=delta if action == "scroll" else None, gesture=gesture)
        summary = self.page.locator("body").inner_text()[:1200]
        errors = "\n".join(self.errors)
        self.geometry = ""
        if action in ("open", "drag", "screenshot"):
            with suppress(Exception):
                warning = self.page.evaluate("() => window.__qwenCheckBoxes?.()")
                if isinstance(warning, str):
                    self.geometry = warning[:400]
        return f"Страница {self.page.viewport_size}. Ошибки JS и загрузки: {errors or 'нет'}\n{self.geometry}\n{summary}", image
