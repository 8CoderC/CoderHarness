"""Build a short project journal from recorded tool events, without reading files."""
import hashlib
import json
import os
from pathlib import PureWindowsPath


def workspace_key(folder):
    normalized = os.path.normcase(os.path.normpath(folder))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def recent(rows, folder):
    key = workspace_key(folder)
    notes = []
    for row in rows:
        if row.get("workspace_key") != key:
            continue
        files, checks = {}, []
        for event in row.get("actions", []):
            name = event.get("name")
            if name in ("write_file", "edit_file") and "error" not in event:
                path = PureWindowsPath(event.get("path", ""))
                if path.parts and not path.anchor and ".." not in path.parts:
                    files[path.as_posix()[:140]] = None
            if name == "browser":
                checks.append({"action": str(event.get("operation", ""))[:24],
                               "error": bool(event.get("error") or event.get("warnings"))})
        if not files and not checks:
            continue
        results = [s["result"][:150] for s in row.get("plan", []) if s.get("result")]
        note = {"edited": list(files)[-5:], "browser": checks[-2:], "plan_results": results[-2:]}
        if len(json.dumps([*notes, note], ensure_ascii=False)) > 2800:
            break
        notes.append(note)
        if len(notes) == 6:
            break
    return notes[::-1]
