"""Run the verified Mem Reduct release through the Windows elevation prompt."""

import ctypes
from ctypes import wintypes
from hashlib import sha256
from time import perf_counter

from basalt_isolated import PROJECT
from telemetry import ram_sample


EXECUTABLE = PROJECT.parent / "Mem Reduct" / "memreduct.exe"
OFFICIAL_SHA256 = "dd55a81d56e8c32918e5190b2ec2a1f2a7edbbca884627439b4b619fdfb5602d"
SEE_MASK_NOCLOSEPROCESS = 0x00000040
SEE_MASK_NOASYNC = 0x00000100
SW_SHOWNORMAL = 1
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
ERROR_CANCELLED = 1223
COMMAND_HANDLED_EXIT_CODE = 575
PROCESS_TIMEOUT_MS = 120_000
COINIT_APARTMENTTHREADED = 2
COINIT_DISABLE_OLE1DDE = 4


class ShellExecuteInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("mask", wintypes.ULONG), ("window", wintypes.HWND),
        ("verb", wintypes.LPCWSTR), ("file", wintypes.LPCWSTR), ("parameters", wintypes.LPCWSTR),
        ("directory", wintypes.LPCWSTR), ("show", ctypes.c_int), ("instance", wintypes.HINSTANCE),
        ("item_id_list", ctypes.c_void_p), ("class_name", wintypes.LPCWSTR), ("class_key", wintypes.HKEY),
        ("hotkey", wintypes.DWORD), ("icon_or_monitor", wintypes.HANDLE), ("process", wintypes.HANDLE),
    ]


def _verify_executable():
    if not EXECUTABLE.is_file():
        raise RuntimeError("Не найден Mem Reduct/memreduct.exe рядом с папкой Coder Harness.")
    if sha256(EXECUTABLE.read_bytes()).hexdigest() != OFFICIAL_SHA256:
        raise RuntimeError("Хеш Mem Reduct не совпал с проверенным x64-релизом 3.5.2.")


def _wait_for_exit(handle):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, wintypes.LPDWORD]
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    try:
        status = kernel.WaitForSingleObject(handle, PROCESS_TIMEOUT_MS)
        if status == WAIT_TIMEOUT:
            raise RuntimeError("Mem Reduct ещё открыт. Закройте окно результата и повторите действие.")
        exit_code = wintypes.DWORD()
        if status != WAIT_OBJECT_0 or not kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            raise ctypes.WinError(ctypes.get_last_error())
        # In 3.5.2, the SDK returns FALSE to wWinMain after handling -clean.
        if exit_code.value not in (0, COMMAND_HANDLED_EXIT_CODE):
            raise RuntimeError(f"Mem Reduct завершился с кодом {exit_code.value}.")
    finally:
        kernel.CloseHandle(handle)


def _run_elevated():
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    shell.ShellExecuteExW.argtypes = [ctypes.POINTER(ShellExecuteInfo)]
    shell.ShellExecuteExW.restype = wintypes.BOOL
    ole = ctypes.WinDLL("ole32")
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole.CoInitializeEx.restype = ctypes.c_long
    ole.CoUninitialize.restype = None
    info = ShellExecuteInfo(size=ctypes.sizeof(ShellExecuteInfo), mask=SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC,
                            verb="runas", file=str(EXECUTABLE), parameters="-clean",
                            directory=str(EXECUTABLE.parent), show=SW_SHOWNORMAL)
    if ole.CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE) < 0:
        raise RuntimeError("Windows не смог подготовить запуск Mem Reduct.")
    try:
        if not shell.ShellExecuteExW(ctypes.byref(info)):
            error = ctypes.get_last_error()
            if error == ERROR_CANCELLED:
                raise RuntimeError("Запрос прав для Mem Reduct отменён.")
            raise ctypes.WinError(error)
        if not info.process:
            raise RuntimeError("Windows не вернул процесс Mem Reduct для ожидания.")
        _wait_for_exit(info.process)
    finally:
        ole.CoUninitialize()


def clean():
    _verify_executable()
    start = perf_counter()
    before = ram_sample()
    _run_elevated()
    return {"before": before, "after": ram_sample(), "seconds": round(perf_counter() - start, 2)}
