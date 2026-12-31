"""Net line changes made by successful tool writes during one answer."""
from difflib import SequenceMatcher
from uuid import uuid4


def diff_lines(before, after):
    """Group lines with three lines of context. Preserve changes to final newlines."""
    old = (before or "").splitlines(keepends=True)
    new = after.splitlines(keepends=True)
    added = removed = 0
    hunks = []
    for group in SequenceMatcher(None, old, new).get_grouped_opcodes(3):
        _, i, _, j, _ = group[0]
        lines = []
        for kind, a, b, c, d in group:
            if kind == "equal":
                lines.extend(" " + line.rstrip("\r\n") for line in old[a:b])
            else:
                removed += b - a
                added += d - c
                for sign, source, start, end in (("-", old, a, b), ("+", new, c, d)):
                    for line in source[start:end]:
                        lines.append(sign + line.rstrip("\r\n"))
                        if not line.endswith(("\r", "\n")):
                            lines.append("\\Нет перевода строки в конце файла")
        hunks.append({"old": i + 1, "new": j + 1, "lines": "\n".join(lines)})
    return added, removed, hunks


class FileChanges:
    def __init__(self, save):
        self.save = save
        self.originals = {}
        self.files = {}

    def record(self, root, file, before, after):
        if file not in self.originals:
            self.originals[file] = (uuid4().hex, before)
        key, original = self.originals[file]
        if original == after:
            if self.files.pop(file, None):
                self.save(key, None)
            return
        added, removed, hunks = diff_lines(original, after)
        info = {"id": key, "path": file.relative_to(root).as_posix(),
                "created": original is None, "added": added, "removed": removed}
        self.files[file] = info
        self.save(key, hunks)

    def summary(self):
        return list(self.files.values())
