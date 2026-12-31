"""Save raw answers, measurements and complete HTML as project artifacts."""

from datetime import datetime
import json
from pathlib import Path
import re


def save_result(directory: Path, name: str, answer: str, metrics: dict):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{name}.txt").write_text(answer, encoding="utf-8")
    (directory / f"{name}.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
    extract = re.search(r"(?is)(<!doctype\s+html\b.*?</html\s*>|<html\b.*?</html\s*>)", answer)
    if extract:
        (directory / f"{name}.html").write_text(extract.group(1), encoding="utf-8")
    return bool(extract)


def run_id():
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")
