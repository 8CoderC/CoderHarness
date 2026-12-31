"""Per-request tool policy and single-use decisions for a streaming chat."""
from threading import Event, Lock
from time import monotonic
from uuid import uuid4


MODES = ("read", "ask", "auto", "full")
WRITES = ("write_file", "edit_file")


class Approvals:
    def __init__(self):
        self.lock = Lock()
        self.pending = {}

    def decide(self, token, allow):
        with self.lock:
            item = self.pending.get(token)
            if not item or item["ready"].is_set():
                raise ValueError("Запрос уже закрыт.")
            item["allow"] = allow
            item["ready"].set()

    def ask(self, emit, details, timeout=600, owner=None):
        token = uuid4().hex
        item = {"ready": Event(), "owner": owner, "name": details.get("name")}
        deadline = monotonic() + timeout
        with self.lock:
            if owner and (decision := owner.automatic(item["name"])) is not None:
                return decision
            self.pending[token] = item
        try:
            emit({"approval": dict(details, token=token)})
            while not item["ready"].wait(min(1, max(0, deadline - monotonic()))):
                if monotonic() >= deadline:
                    raise TimeoutError("Время подтверждения истекло. Действие отменено.")
                # Detect a stopped stream even while the model is idle.
                emit({"waiting": True})
            return item["allow"]
        finally:
            with self.lock:
                self.pending.pop(token, None)


class Access:
    def __init__(self, mode, ask, *, web_auto=False):
        if mode not in MODES:
            raise ValueError("Неизвестный режим доступа.")
        self.mode, self.ask = mode, ask
        self.web_auto = web_auto and mode != "read"

    def allow(self, name, args, folder=None):
        if name == "mcp_call":
            return self.mode != "read" and bool(self.ask and self.ask(args))
        if self.mode == "full" or name in ("list_files", "read_file"):
            return True
        if self.mode == "read":
            return False
        if self.web_auto and name in ("search", "web_read", "web_image"):
            return True
        if name == "web_browser":
            return self.ask({"name": name, "path": args["url"], "content": args["details"]})
        if name == "browser":
            # Interactions stay in an offline, disposable browser context.
            if args.get("action") != "open" or self.mode == "auto":
                return True
            return self.ask({"name": name, "path": str(folder.resolve(args["path"])) if args.get("path")
                             else "Черновик HTML", "content": args.get("html", "")})
        if name == "search":
            return self.ask({"name": name, "path": "DuckDuckGo", "content": args["query"]})
        if name in ("web_read", "web_image"):
            return self.ask({"name": name, "path": args["title"], "content": args["url"]})
        if name not in WRITES:
            return False
        path = folder.resolve(args.get("path"))
        # Automatic approval is intentionally narrow. Even an existing .txt
        # file can contain valuable work, so replacing it requires a decision.
        if (self.mode == "auto" and not path.exists() and path not in folder.seen
                and name == "write_file" and path.suffix.lower() in (".txt", ".md", ".csv", ".html", ".css")
                and not any(p.startswith(".") for p in path.relative_to(folder.root).parts)):
            return True
        return self.ask({"name": name, "path": str(path), "exists": path.exists(),
                         "old": args.get("old"), "content": args.get("new" if name == "edit_file" else "content")})


class RunControl(Access):
    """One stream, one capability. Serialize approval changes with registration."""
    def __init__(self, approvals, emit, draft):
        self.approvals = approvals
        self.inbox = []
        self.total = 0
        self.closed = False
        self.token = uuid4().hex
        super().__init__(draft.access, lambda details: approvals.ask(emit, details, owner=self),
                         web_auto=draft.web_auto)

    def automatic(self, name):
        if self.mode == "read":
            return False
        if name == "mcp_call":
            return None
        if self.mode == "full" or (self.web_auto and name in ("search", "web_read", "web_image")):
            return True
        if self.mode == "auto" and name == "browser":
            return True

    def change(self, body):
        with self.approvals.lock:
            if self.closed:
                raise ValueError("Ответ уже завершается. Отправьте сообщение ещё раз.")
            if "message" in body:
                text = body["message"]
                if not isinstance(text, str) or not text.strip() or self.total + len(text) > 16000:
                    raise ValueError("Для уточнений доступно до 16 000 символов за ход.")
                self.inbox.append(text.strip())
                self.total += len(text)
                return {}
            mode, web = body.get("mode"), body.get("web_auto", False)
            if mode not in MODES or type(web) is not bool:
                raise ValueError("Проверьте режим доступа.")
            self.mode, self.web_auto = mode, web and mode in ("ask", "auto")
            for key, item in self.approvals.pending.items():
                if item["owner"] is self and not item["ready"].is_set():
                    decision = self.automatic(item["name"])
                    if decision is not None:
                        item["allow"] = decision
                        item["ready"].set()
                        return {"resolved": key}
            return {}

    def receive(self, finishing=False):
        with self.approvals.lock:
            messages, self.inbox = self.inbox, []
            if finishing and not messages:
                self.closed = True
            return messages
