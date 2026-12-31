"""Keep Playwright's event pump running while Basalt is busy or waiting for approval."""
from concurrent.futures import Future
from queue import Empty, Queue
from threading import Event, Thread

from page_tools import PageTools


class LiveBrowser:
    def __init__(self, folder, emit):
        self.tools = PageTools(folder, emit, live=True)
        self.commands = Queue()
        self.thread = None
        self.frame_count = 0
        self.viewport_size = {}
        self.errors = []
        self.finished = Event()

    @property
    def geometry(self):
        return self.tools.geometry

    @property
    def scale(self):
        return self.tools.scale

    def interact(self, events):
        if not isinstance(events, list) or not 1 <= len(events) <= 32:
            raise ValueError("Неверные события страницы.")
        result = Future()
        self.commands.put((events, result))
        result.result(timeout=5)

    def _input(self, events):
        mouse = self.tools.page.mouse
        for event in events:
            kind, x, y, value = event
            if kind == "resize" and self.scale == 1 and type(x) is int and type(y) is int and (
                    200 <= x <= 1920 and 200 <= y <= 1920 and x * y <= 2100000):
                self.viewport_size = {"width": x, "height": y}
                self.tools.page.set_viewport_size(self.viewport_size)
                continue
            if not all(isinstance(v, (float, int)) and 0 <= v <= 1 for v in (x, y)):
                raise ValueError("Координаты вне страницы.")
            mouse.move(x * (self.viewport_size["width"] - 1), y * (self.viewport_size["height"] - 1))
            if kind in ("down", "up") and value in ("left", "middle", "right"):
                getattr(mouse, kind)(button=value)
            elif kind == "wheel" and type(value) is int:
                mouse.wheel(0, max(-3000, min(3000, value)))
            elif kind != "move":
                raise ValueError("Неизвестное действие мыши.")

    def action(self, **args):
        if self.thread is None:
            self.thread = Thread(target=self._run, daemon=True, name="Qwen browser")
            self.thread.start()
        result = Future()
        self.commands.put((args, result))
        return result.result()

    def close(self):
        if self.thread:
            self.commands.put(None)
            self.thread.join()

    def _run(self):
        # All Playwright calls, including shutdown, must run on the creating thread.
        tools = self.tools
        try:
            while True:
                try:
                    command = self.commands.get(block=tools.cast is None)
                except Empty:
                    try:
                        tools.page.wait_for_timeout(25)
                    except Exception:
                        tools.cast = None
                    continue
                if command is None:
                    return
                args, result = command
                try:
                    if isinstance(args, list):
                        result.set_result(self._input(args))
                        continue
                    observation = tools.action(**args)
                    self.viewport_size = tools.page.viewport_size
                    self.errors = tools.errors.copy()
                    self.frame_count = tools.frame_count
                    result.set_result(observation)
                except Exception as error:
                    self.frame_count = tools.frame_count
                    result.set_exception(error)
        finally:
            self.finished.set()
            tools.close()
