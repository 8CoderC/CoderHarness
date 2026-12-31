"""Own the isolated engine and benchmark processes started from the app."""

from functools import partial
import subprocess
import sys
from threading import Event, Lock, Thread

import mem_reduct
from runtime import PROJECT, PROFILE_OPTIONS, TEST_PORT, WORK_PORT, NO_WINDOW, engine, is_listening


class LabJobs:
    def __init__(self, workspace=PROJECT / "runs" / "chat-engine"):
        self.workspace = workspace
        self.lock = Lock()
        self.thread = None
        self.stop = Event()
        self.mode = None
        self.profile = None
        self.ready = False
        self.message = ""
        self.cleanup = None
        self.system_cleanup = {}

    def state(self):
        with self.lock:
            return {"mode": self.mode, "ready": self.ready, "message": self.message, "cleanup": self.cleanup,
                    "profile": self.profile, "system_cleanup": dict(self.system_cleanup)}

    def start(self, mode, profiles, *, include_vision=False, clean_system=False):
        with self.lock:
            if self.mode or is_listening(WORK_PORT) or is_listening(TEST_PORT):
                raise ValueError("Другой сервер Basalt уже занят. Дождитесь завершения его работы.")
            if not profiles or any(profile not in PROFILE_OPTIONS for profile in profiles):
                raise ValueError("Выберите существующий профиль.")
            self.mode = mode
            self.profile = profiles[0] if mode == "chat" else None
            self.message = "Подготовка Basalt…"
            self.cleanup = None
            self.system_cleanup.clear()
            self.stop.clear()
            task = (partial(self._serve, profiles[0], clean_system) if mode == "chat"
                    else partial(self._benchmark, profiles, include_vision))
            self.thread = Thread(target=self._run, args=(task,), daemon=True)
            self.thread.start()

    def stop_chat(self):
        with self.lock:
            if self.mode != "chat":
                raise ValueError("Coder Harness не запускал этот экземпляр Basalt.")
            self.ready = False
            self.message = "Выгружаю модель и проверяю дочерние процессы…"
            self.stop.set()

    def _run(self, task):
        try:
            task()
        except (OSError, RuntimeError, ValueError) as error:
            self._say(str(error))
        finally:
            with self.lock:
                self.ready = False
                self.mode = None
                self.profile = None

    def _say(self, message):
        with self.lock:
            self.message = message

    def _serve(self, profile, clean_system):
        before = partial(self._run_cleaner, "before") if clean_system else None
        after = partial(self._after_stop, clean_system)
        with engine(profile, self.workspace, cancel=self.stop, before_start=before, after_stop=after):
            with self.lock:
                if not self.stop.is_set():
                    self.message = "Модель готова"
                    self.ready = True
            self.stop.wait()

    def _run_cleaner(self, phase):
        context = "перед загрузкой" if phase == "before" else "после выгрузки"
        with self.lock:
            self.system_cleanup[phase] = {"status": "running"}
            self.message = f"Mem Reduct {context}. Подтвердите запрос Windows и закройте окно результата."
        try:
            result = mem_reduct.clean()
        except (OSError, RuntimeError) as error:
            with self.lock:
                self.system_cleanup[phase] = {"status": "error", "error": str(error)}
            raise RuntimeError(f"Mem Reduct {context}: {error}") from error
        with self.lock:
            self.system_cleanup[phase] = {"status": "finished", **result}
            if phase == "before":
                self.message = "Mem Reduct завершился. Загружаю Basalt…"

    def _after_stop(self, clean_system, cleanup):
        with self.lock:
            self.ready = False
            self.cleanup = cleanup
        message = "Модель выгружена. Дочерние процессы завершены."
        if clean_system:
            try:
                self._run_cleaner("after")
            except RuntimeError as error:
                message = f"{message} {error}"
            else:
                message = f"{message} Mem Reduct завершился."
        self._say(message)

    def _benchmark(self, profiles, include_vision):
        command = [sys.executable, "-X", "utf8", "-B", str(PROJECT / "benchmark.py"), *profiles]
        if include_vision:
            command.append("--vision")
        with subprocess.Popen(command, cwd=PROJECT, creationflags=NO_WINDOW, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding="utf-8") as process:
            for line in process.stdout:
                self._say(line.strip())
            code = process.wait()
        self._say("Тесты завершены" if code == 0 else "Часть тестов завершилась с ошибкой. См. журналы в runs.")

    def chat_port(self):
        if self.state()["ready"]:
            return TEST_PORT
        if is_listening(WORK_PORT):
            return WORK_PORT
        raise ValueError("Запустите Basalt в панели подключения.")
