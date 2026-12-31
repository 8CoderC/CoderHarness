"""Workspace capabilities. Only the native chooser can introduce a root."""
import hashlib
import os
from pathlib import Path, PureWindowsPath
import stat
import subprocess
import sys
from tempfile import NamedTemporaryFile
from threading import Lock

MAX_TEXT = 1024 * 1024
BLOCKED = {".git", ".svn", ".hg", ".ssh", ".aws", ".codex", ".agents", ".venv", "node_modules", ".harness"}
WRITE_LOCK = Lock()


def choose():
    result = subprocess.run([sys.executable, "-B", __file__], capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=600)
    if result.returncode:
        raise RuntimeError("Не удалось открыть окно выбора папки Windows.")
    value = result.stdout.decode("utf-8")
    return str(Folder(value).root) if value else None


def allowed(name):
    return (name.lower() not in BLOCKED and not name.lower().startswith(".env")
            and not name.lower().endswith((".pem", ".key", ".pfx", ".lnk", ".url"))
            and name == name.rstrip(" .") and ":" not in name and "~" not in name
            and not os.path.isreserved(name))


def check_link(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (stat.S_ISREG(info.st_mode) and info.st_nlink > 1)):
        raise ValueError("Ссылки и точки подключения недоступны.")


class Folder:
    def __init__(self, root):
        path = Path(root)
        if not path.is_absolute() or str(path).startswith("\\\\") or path == path.parent:
            raise ValueError("Выберите локальную подпапку, а не весь диск или сетевой путь.")
        check_link(path)
        self.root = path.resolve(strict=True)
        if ".harness" in (part.lower() for part in self.root.parts):
            raise ValueError("Папка настроек Coder Harness недоступна.")
        if not self.root.is_dir() or self.root != path:
            raise ValueError("Папка недоступна или содержит перенаправление.")
        self.seen = {}
        self.last_write = None

    def resolve(self, name):
        if not isinstance(name, str) or not name or len(name) > 512:
            raise ValueError("Укажите относительный путь.")
        tail = PureWindowsPath(name)
        if tail.anchor or any(not allowed(part) for part in tail.parts):
            raise ValueError("Недопустимый путь внутри рабочей папки.")
        path = self.root
        check_link(path)
        for part in tail.parts:
            path /= part
            check_link(path)
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("Выход за пределы папки.")
        return path

    def entries(self, path="."):
        entries = []
        for child in self.resolve(path).iterdir():
            if not allowed(child.name):
                continue
            try:
                check_link(child)
                entries.append(child.name + ("/" if child.is_dir() else ""))
            except (OSError, ValueError):
                continue
            if len(entries) >= 200:
                entries.append("… (первые 200)")
                break
        return sorted(entries, key=lambda name: (not name.endswith("/"), name.casefold()))

    def listing(self, path="."):
        return "\n".join(sorted(self.entries(path))) or "Пустая папка"

    @staticmethod
    def _bytes(path):
        with path.open("rb") as stream:
            data = stream.read(MAX_TEXT + 1)
        if len(data) > MAX_TEXT or b"\x00" in data:
            raise ValueError("Нужен текст UTF-8 до 1 МиБ.")
        return data

    def read(self, path, offset=0):
        if type(offset) is not int or offset < 0:
            raise ValueError("Неверное смещение.")
        file = self.resolve(path)
        data = self._bytes(file)
        text = data.decode("utf-8")
        self.seen[file] = hashlib.sha256(data).digest()
        end = offset + 24000
        return text[offset:end] + (f"\n[… продолжение с offset={end}]" if end < len(text) else "")

    def edit(self, path, old, new):
        if not isinstance(old, str) or not old or not isinstance(new, str):
            raise ValueError("Укажи непустой исходный текст и замену.")
        file = self.resolve(path)
        data = self._bytes(file)
        if self.seen.get(file) != hashlib.sha256(data).digest():
            raise ValueError("Перед правкой прочитай актуальный файл.")
        text = data.decode("utf-8")
        if text.count(old) != 1:
            raise ValueError("Исходный фрагмент должен встречаться ровно один раз.")
        return self.write(path, text.replace(old, new, 1))

    def write(self, path, content):
        if not isinstance(content, str) or "\x00" in content or len(content.encode()) > MAX_TEXT:
            raise ValueError("Нужен текст UTF-8 до 1 МиБ.")
        with WRITE_LOCK:
            file = self.resolve(path)
            if file == self.root or file.suffix.lower() in {".exe", ".dll", ".com", ".scr", ".sys", ".msi"}:
                raise ValueError("Нужен путь к текстовому файлу.")
            file.parent.mkdir(parents=True, exist_ok=True)
            exists = file.exists()
            before = self._bytes(file) if exists else None
            if exists and self.seen.get(file) != hashlib.sha256(before).digest():
                raise ValueError("Файл существует или изменился. Сначала прочитай его с помощью read_file.")
            tmp = NamedTemporaryFile(dir=file.parent, delete=False)
            try:
                with tmp:
                    tmp.write(content.encode())
                self.resolve(path)
                # On Windows rename refuses to overwrite a concurrently created file.
                if exists:
                    if self.seen[file] != hashlib.sha256(self._bytes(file)).digest():
                        raise ValueError("Файл изменился во время записи. Прочитай его снова.")
                    os.replace(tmp.name, file)
                else:
                    os.rename(tmp.name, file)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
            self.seen[file] = hashlib.sha256(content.encode()).digest()
            self.last_write = (file, before.decode("utf-8") if exists else None, content)
        return f"Сохранён {path}, символов {len(content)}"


if __name__ == "__main__":
    from tkinter import Tk, filedialog
    window = Tk()
    window.withdraw()
    window.attributes("-topmost", True)
    folder = filedialog.askdirectory(parent=window, title="Папка для чтения и записи Qwen", mustexist=True)
    window.destroy()
    sys.stdout.buffer.write(folder.encode("utf-8"))
