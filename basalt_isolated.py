"""Run the installed Basalt server with its cache under this project."""

import _thread
import ctypes
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread


PROJECT = Path(__file__).resolve().parent
BASALT = Path(os.environ.get("BASALT_HOME") or PROJECT.parent / "basalt").expanduser().resolve()


def wait_for_stop():
    # The parent holds this pipe open for the lifetime of its private engine.
    sys.stdin.buffer.read(1)
    _thread.interrupt_main()


def check_engine(executable):
    # Only this isolated server and its children inherit the Windows error mode.
    kernel = ctypes.windll.kernel32
    kernel.SetErrorMode(kernel.GetErrorMode() | 0x0001 | 0x8000)  # FAILCRITICALERRORS | NOOPENFILEERRORBOX
    probe = subprocess.run([executable, "--list-flags"], capture_output=True, timeout=15)
    if probe.returncode:
        code = probe.returncode & 0xffffffff
        detail = probe.stderr.decode(errors="replace").strip()[-500:]
        if code == 0xC0000135:
            detail = "Не найдена DLL. Проверьте доступ к CUDA 13 (cublas64_13.dll) в PATH процесса."
        raise RuntimeError(f"Basalt (0x{code:08X}): {detail}")


def main() -> int:
    workspace = Path(sys.argv.pop(1)).resolve()
    if not workspace.is_relative_to(PROJECT / "runs"):
        raise ValueError("The Basalt cache must stay inside the local runs directory")
    workspace.mkdir(parents=True, exist_ok=True)
    os.chdir(BASALT)
    check_engine(sys.argv[sys.argv.index("--engine-bin") + 1])
    sys.path.insert(0, str(BASALT))
    from serve.engine import modelfile
    from serve.server import main as serve

    modelfile.cache_root = lambda: workspace / "cache"
    Thread(target=wait_for_stop, daemon=True, name="lab-stop").start()
    return serve()


if __name__ == "__main__":
    sys.exit(main())
