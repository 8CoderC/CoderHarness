"""Start one dedicated Basalt instance with project-owned logs and settings."""

from contextlib import contextmanager
import json
import msvcrt
import os
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic, sleep

from basalt_isolated import BASALT, PROJECT
from client import request_json
from shutdown import close_engine
from telemetry import memory_sample


TEST_PORT = 8091
WORK_PORT = 8090
PYTHON = BASALT / ".venv" / "Scripts" / "python.exe"
NO_WINDOW = subprocess.CREATE_NO_WINDOW
DEFAULT_PROFILE = "auto-100k"
PROFILE_OPTIONS = {
    "auto-100k": {"vision": "dynamic", "expert_ram": 8},
    "text-100k": {"vision": "off", "expert_ram": 10},
}


def profile(name, port):
    options = PROFILE_OPTIONS[name]
    if not (BASALT / "config.json").is_file():
        raise RuntimeError("Укажите папку Basalt в BASALT_HOME или запустите сервер отдельно на 127.0.0.1:8090.")
    settings = json.loads((BASALT / "config.json").read_text(encoding="utf-8-sig"))
    settings["server"].update(host="127.0.0.1", port=port, **{"totals-file": "off", "health-loading": 503})
    model = settings["models"][0]
    model.update({
        "model": str((BASALT / model["model"]).resolve()), "vision": options["vision"], "kv": "int8",
        "max-context": 110592, "max-running": 1, "fit-max-tokens": True,
    })
    settings["engine"].update({
        "expert-cache": "auto", "prompt-cache": 3, "ple-io": "direct", "conversation-cache-mib": 0,
        "vram-reserve-mib": 2432, "ram-reserve-mib": 4096, "checkpoint-pool-mib": 192,
        "resident-budget-gib": options["expert_ram"],
    })
    return settings


def runtime_environment():
    environment = os.environ.copy()
    cuda_bin = Path(os.environ["ProgramFiles"]) / "NVIDIA GPU Computing Toolkit/CUDA/v13.0/bin"
    paths = [str(PYTHON.parent), str(cuda_bin), str(cuda_bin / "x64")]
    paths.extend(str(dll.parent) for dll in (PROJECT / "vendor").glob("*/bin/avformat-*.dll"))
    environment["PATH"] = os.pathsep.join([*paths, environment.get("PATH", "")])
    environment["PYTHONIOENCODING"] = "utf-8"
    return environment


def is_listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


@contextmanager
def engine_lock():
    directory = PROJECT / "runs"
    directory.mkdir(exist_ok=True)
    with (directory / "basalt.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError("Coder Harness уже использует видеокарту") from error
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def wait_for_engine(process, port, cancel):
    deadline = monotonic() + 210
    while monotonic() < deadline:
        if cancel is not None and cancel.is_set():
            return
        if process.poll() is not None:
            raise RuntimeError(f"Basalt stopped with exit code {process.returncode}")
        if is_listening(WORK_PORT):
            raise RuntimeError("Рабочий Basalt запущен. Тестовый экземпляр будет закрыт.")
        try:
            if request_json(port, "/health", timeout=1).get("loaded"):
                return
            sleep(0.75)
        except (OSError, RuntimeError):
            sleep(0.75)
    raise TimeoutError("Basalt did not become ready in 210 seconds")


@contextmanager
def engine(name, workspace, port=TEST_PORT, *, cancel=None, before_start=None, after_stop=None):
    with engine_lock(), _run_engine(name, workspace, port, cancel, before_start, after_stop):
        yield


@contextmanager
def _run_engine(name, workspace, port, cancel, before_start, after_stop):
    if is_listening(WORK_PORT) or is_listening(port):
        raise RuntimeError("Рабочий или тестовый порт уже занят. Дождитесь окончания текущей сессии.")
    workspace.mkdir(parents=True, exist_ok=True)
    config = workspace / "config.json"
    config.write_text(json.dumps(profile(name, port), indent=2, ensure_ascii=False), encoding="utf-8")
    launch = [str(PYTHON), "-B", str(PROJECT / "basalt_isolated.py"), str(workspace),
              "--config", str(config), "--engine-bin", str(BASALT / "bin/basalt.exe")]
    if before_start is not None:
        before_start()
    if cancel is not None and cancel.is_set():
        raise RuntimeError("Запуск Basalt отменён до загрузки модели.")
    if is_listening(WORK_PORT) or is_listening(port):
        raise RuntimeError("Порт Basalt заняли во время подготовки. Модель не запущена.")
    with (workspace / "server.log").open("wb") as log:
        before_load = memory_sample()
        process = subprocess.Popen(launch, cwd=PROJECT, env=runtime_environment(),
                                   stdin=subprocess.PIPE, stdout=log, stderr=log, creationflags=NO_WINDOW)
        try:
            try:
                wait_for_engine(process, port, cancel)
            except RuntimeError as error:
                if process.poll() is not None:
                    lines = (workspace / "server.log").read_text(encoding="utf-8", errors="replace").splitlines()
                    if lines and lines[-1].startswith("RuntimeError: Basalt (0x"):
                        raise RuntimeError(lines[-1].removeprefix("RuntimeError: ")) from error
                raise
            yield
        finally:
            cleanup = close_engine(process, workspace, before_load)
            if after_stop is not None:
                after_stop(cleanup)


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_PROFILE
    with engine(name, PROJECT / "runs" / "chat-engine"):
        print(f"Basalt ready on 127.0.0.1:{TEST_PORT}. Ctrl+C to close.", flush=True)
        while True:
            sleep(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Chat engine stopped.")
