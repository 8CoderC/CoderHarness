"""Store local dialogs, streamed turns, and their original attachment bytes."""

import base64
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import sqlite3
import zlib
from uuid import uuid4


DIALOG_ID = r"[a-f0-9]{32}"
MODEL_BODY_LIMIT = 36 * 1024 * 1024
IMPROVE_PROMPT = (
    "Перепроверь свой предыдущий ответ как черновик по исходному заданию и требованиям из диалога. "
    "Найди и исправь конкретные ошибки, пропуски и противоречия. Сохрани удачные детали, язык, формат и "
    "всю запрошенную функциональность. Для кода проверь логику, крайние случаи и совместимость частей. "
    "Верни целиком лучшую готовую версию ответа без отчёта о правках, заглушек и сокращений неизменённых частей. "
    "Если требовался один файл, выдай весь файл в исходном формате. Не выдумывай факты или результаты проверок."
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS dialogs (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    updated TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    active_turn INTEGER,
    project_id TEXT REFERENCES projects(id),
    effort TEXT NOT NULL DEFAULT 'off'
);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY,
    dialog_id TEXT NOT NULL REFERENCES dialogs(id),
    prompt TEXT NOT NULL,
    answer TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    notice TEXT,
    metrics TEXT,
    run TEXT,
    html INTEGER NOT NULL DEFAULT 0,
    created_at TEXT,
    effort TEXT NOT NULL DEFAULT 'off',
    reasoning TEXT NOT NULL DEFAULT '',
    segments TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS turns_by_dialog ON turns(dialog_id, id);
CREATE TABLE IF NOT EXISTS browser_shots (
    id TEXT PRIMARY KEY,
    turn_id INTEGER NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
    png BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS browser_clips (
    id TEXT PRIMARY KEY,
    turn_id INTEGER NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
    webm BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS file_previews (
    id TEXT PRIMARY KEY REFERENCES file_changes(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    source BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS file_changes (
    id TEXT PRIMARY KEY,
    turn_id INTEGER NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
    hunks BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS reply_versions (
    turn_id INTEGER NOT NULL REFERENCES turns(id),
    version INTEGER NOT NULL,
    snapshot TEXT NOT NULL,
    PRIMARY KEY (turn_id, version)
);
CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY,
    turn_id INTEGER NOT NULL REFERENCES turns(id),
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    mime TEXT NOT NULL,
    data BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS attachments_by_turn ON attachments(turn_id, id);
"""


class DialogMissing(LookupError):
    pass


class DialogConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class Upload:
    name: str
    kind: str
    mime: str
    data: bytes


@dataclass(frozen=True)
class Turn:
    dialog: dict
    id: int
    continuation: bool
    attachments: list[dict]
    effort: str
    created_at: str | None
    reasoning: str = ""
    improve: bool = False
    parent_version: int | None = None
    search: dict | None = None


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _summary(row):
    return {key: row[key] for key in ("id", "title", "updated", "revision", "project_id", "effort", "folder")} | {
        "busy": row["active_turn"] is not None,
    }


def _prompt_with_notes(row):
    text = row["prompt"]
    for segment in json.loads(row["segments"]):
        for note in segment.get("clarifications", []):
            text += "\n\nУточнение пользователя: " + note
    return text


def _segments(row):
    return json.loads(row["segments"]) or ([json.loads(row["metrics"])] if row["metrics"] else [])


def _migrate(db):
    additions = {
        "projects": {"folder": "TEXT"},
        "dialogs": {"project_id": "TEXT REFERENCES projects(id)", "effort": "TEXT NOT NULL DEFAULT 'off'",
                    "folder": "TEXT", "memory": "TEXT"},
        "turns": {"created_at": "TEXT", "effort": "TEXT NOT NULL DEFAULT 'off'", "version": "INTEGER NOT NULL DEFAULT 1",
                  "reasoning": "TEXT NOT NULL DEFAULT ''", "segments": "TEXT NOT NULL DEFAULT '[]'"},
    }
    for table, columns in additions.items():
        existing = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
        for name, definition in columns.items():
            if name not in existing:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


REPLY_FIELDS = ("answer", "status", "notice", "metrics", "run", "html", "created_at", "effort",
                "reasoning", "segments", "version")


def _archive(db, row):
    # Only the selected version lives in turns. Prompt and attachments are shared.
    snapshot = {key: row[key] for key in REPLY_FIELDS}
    db.execute("INSERT INTO reply_versions VALUES (?, ?, ?)",
               (row["id"], row["version"], json.dumps(snapshot, ensure_ascii=False)))


def _version(db, turn_id, version):
    row = db.execute("SELECT snapshot FROM reply_versions WHERE turn_id = ? AND version = ?",
                     (turn_id, version)).fetchone()
    if not row:
        raise DialogMissing("Версия ответа не найдена.")
    return json.loads(row["snapshot"])


def _excerpt(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit // 2] + "\n[…]\n" + text[-limit // 2:]


class DialogStore:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode = WAL").fetchone()
            db.executescript(SCHEMA)
        with self._database(write=True) as db:
            _migrate(db)
            # A previously terminated server cannot finish its in-flight turns.
            db.execute("UPDATE turns SET status = 'stopped' WHERE status = 'pending'")
            db.execute("UPDATE dialogs SET active_turn = NULL WHERE active_turn IS NOT NULL")

    @contextmanager
    def _database(self, *, write=False):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db

    def list(self):
        with self._database() as db:
            return [_summary(row) for row in db.execute("SELECT * FROM dialogs ORDER BY updated DESC, id")]

    def delete(self, dialog_id, revision):
        with self._database(write=True) as db:
            self._writable_dialog(db, dialog_id, revision)
            # Media and file history cascade from turns. These two older tables do not.
            db.execute("DELETE FROM attachments WHERE turn_id IN "
                       "(SELECT id FROM turns WHERE dialog_id=?)", (dialog_id,))
            db.execute("DELETE FROM reply_versions WHERE turn_id IN "
                       "(SELECT id FROM turns WHERE dialog_id=?)", (dialog_id,))
            db.execute("DELETE FROM turns WHERE dialog_id=?", (dialog_id,))
            db.execute("DELETE FROM dialogs WHERE id=?", (dialog_id,))

    def search(self, query, project_id=None):
        with self._database() as db:
            db.create_function("casefold", 1, str.casefold, deterministic=True)
            rows = db.execute(
                """SELECT dialogs.* FROM dialogs
                   WHERE (:project IS NULL OR project_id = :project)
                     AND (instr(casefold(coalesce(title, '')), :query) > 0 OR EXISTS (
                         SELECT 1 FROM turns WHERE dialog_id = dialogs.id
                           AND (instr(casefold(coalesce(prompt, '')), :query) > 0
                                OR instr(casefold(coalesce(answer, '')), :query) > 0
                                OR EXISTS (SELECT 1 FROM reply_versions v WHERE v.turn_id = turns.id
                                    AND instr(casefold(json_extract(v.snapshot, '$.answer')), :query) > 0))
                     ))
                   ORDER BY updated DESC, id""",
                {"query": query.casefold(), "project": project_id},
            )
            return [_summary(row) for row in rows]

    def projects(self):
        with self._database() as db:
            return [dict(row) for row in db.execute("SELECT id, name, folder FROM projects ORDER BY name COLLATE NOCASE, id")]

    def set_folder(self, scope, key, revision, folder):
        # NULL inherits the project, empty explicitly disables it for a chat.
        with self._database(write=True) as db:
            if scope == "chat":
                self._writable_dialog(db, key, revision)
                db.execute("UPDATE dialogs SET folder=?, revision=revision+1 WHERE id=?", (folder, key))
                return _summary(self._dialog(db, key))
            if scope != "project" or not db.execute("SELECT 1 FROM projects WHERE id=?", (key,)).fetchone():
                raise DialogMissing("Проект не найден.")
            if db.execute("SELECT 1 FROM dialogs WHERE project_id=? AND active_turn IS NOT NULL", (key,)).fetchone():
                raise DialogConflict("Дождитесь окончания работы в проекте.")
            db.execute("UPDATE projects SET folder=? WHERE id=?", (folder, key))
            db.execute("UPDATE dialogs SET revision=revision+1 WHERE project_id=? AND folder IS NULL", (key,))
            return {"folder": folder}

    def working_folder(self, turn):
        if turn.dialog["folder"] is not None or not turn.dialog["project_id"]:
            return turn.dialog["folder"]
        with self._database() as db:
            return db.execute("SELECT folder FROM projects WHERE id=?", (turn.dialog["project_id"],)).fetchone()[0]

    def create_project(self, name):
        project = {"id": uuid4().hex, "name": name}
        with self._database(write=True) as db:
            try:
                db.execute("INSERT INTO projects (id, name) VALUES (:id, :name)", project)
            except sqlite3.IntegrityError as error:
                raise DialogConflict("Проект с таким названием уже есть.") from error
        return project

    def set_effort(self, dialog_id, revision, effort):
        with self._database(write=True) as db:
            self._writable_dialog(db, dialog_id, revision)
            db.execute("UPDATE dialogs SET effort = ?, revision = revision + 1 WHERE id = ?", (effort, dialog_id))
            return _summary(self._dialog(db, dialog_id))

    def select_version(self, dialog_id, revision, turn_id, version):
        with self._database(write=True) as db:
            self._writable_dialog(db, dialog_id, revision)
            row = self._reply(db, dialog_id, turn_id)
            selected = _version(db, turn_id, version)
            _archive(db, row)
            assignments = ", ".join(f"{key} = :{key}" for key in REPLY_FIELDS)
            db.execute(f"UPDATE turns SET {assignments} WHERE id = :id", selected | {"id": turn_id})
            db.execute("DELETE FROM reply_versions WHERE turn_id = ? AND version = ?", (turn_id, version))
            db.execute("UPDATE dialogs SET revision = revision + 1, memory=NULL WHERE id = ?", (dialog_id,))

    @staticmethod
    def _reply(db, dialog_id, turn_id):
        row = db.execute("SELECT * FROM turns WHERE dialog_id = ? AND id = ?", (dialog_id, turn_id)).fetchone()
        if not row:
            raise DialogMissing("Ответ не найден.")
        return row

    def get(self, dialog_id):
        with self._database() as db:
            current = self._dialog(db, dialog_id)
            dialog = _summary(current)
            dialog["memory_through"] = json.loads(current["memory"] or "{}").get("through", 0)
            turns = [dict(row) for row in db.execute(
                """SELECT id, prompt, answer, status, notice, metrics, run, html, created_at, effort, reasoning, segments,
                          version, 1 + (SELECT count(*) FROM reply_versions WHERE turn_id = turns.id) AS version_count
                   FROM turns WHERE dialog_id = ? ORDER BY id""",
                (dialog_id,),
            )]
            files = {}
            for row in db.execute("""
                SELECT a.id, a.turn_id, a.name, a.kind FROM attachments a
                JOIN turns t ON t.id = a.turn_id WHERE t.dialog_id = ? ORDER BY a.id
            """, (dialog_id,)):
                entry = dict(row)
                files.setdefault(entry.pop("turn_id"), []).append(entry)
            archives = {}
            for row in db.execute("""
                SELECT v.turn_id, v.version, json_extract(v.snapshot, '$.answer') AS answer,
                       json_extract(v.snapshot, '$.segments') AS segments
                FROM reply_versions v JOIN turns t ON t.id=v.turn_id
                WHERE t.dialog_id=? ORDER BY v.turn_id, v.version
            """, (dialog_id,)):
                entry = {"version": row["version"], "answer": row["answer"]}
                segments = json.loads(row["segments"] or "[]")
                changes = [file for s in segments for file in s.get("changes", [])]
                if changes:
                    entry["changes"] = changes
                archives.setdefault(row["turn_id"], []).append(entry)
            for turn in turns:
                turn["archives"] = archives.get(turn["id"], [])
                turn["attachments"] = files.get(turn["id"], [])
                turn["segments"] = _segments(turn)
                turn["metrics"] = json.loads(turn["metrics"]) if turn["metrics"] else None
            return dialog | {"turns": turns}

    def save_shot(self, turn, image):
        key = uuid4().hex
        png = base64.b64decode(image.split(",", 1)[1], validate=True)
        with self._database(write=True) as db:
            db.execute("INSERT INTO browser_shots VALUES (?, ?, ?)", (key, turn.id, png))
        return key

    def shot(self, key):
        with self._database() as db:
            row = db.execute("SELECT png FROM browser_shots WHERE id=?", (key,)).fetchone()
        if not row:
            raise DialogMissing("Снимок не найден.")
        return row["png"]

    def save_clip(self, turn, clip):
        key = uuid4().hex
        data = base64.b64decode(clip.split(",", 1)[1], validate=True)
        with self._database(write=True) as db:
            db.execute("INSERT INTO browser_clips VALUES (?, ?, ?)", (key, turn.id, data))
        return key

    def clip(self, key):
        with self._database() as db:
            row = db.execute("SELECT webm FROM browser_clips WHERE id=?", (key,)).fetchone()
        if not row:
            raise DialogMissing("Видео не найдено.")
        return row["webm"]

    def save_preview(self, key, path, source):
        with self._database(write=True) as db:
            db.execute("INSERT OR REPLACE INTO file_previews VALUES (?, ?, ?)",
                       (key, path, zlib.compress(source.encode())))

    def preview(self, key):
        # Resolve only a recorded change. Never accept arbitrary paths from the tab.
        with self._database() as db:
            row = db.execute("""SELECT f.path, f.source, t.segments, d.folder, p.folder AS inherited
                FROM file_changes c JOIN turns t ON c.turn_id=t.id JOIN dialogs d ON t.dialog_id=d.id
                LEFT JOIN projects p ON d.project_id=p.id LEFT JOIN file_previews f ON f.id=c.id
                WHERE c.id=?""", (key,)).fetchone()
        if not row:
            raise DialogMissing("Файл не найден.")
        path = row["path"] or next((f["path"] for s in json.loads(row["segments"])
                                    for f in s.get("changes", []) if f["id"] == key), None)
        if not path:
            raise DialogMissing("Выберите версию ответа с этим файлом.")
        folder = row["folder"] if row["folder"] is not None else row["inherited"]
        source = zlib.decompress(row["source"]).decode() if row["source"] is not None else None
        return path, folder, source

    def save_change(self, turn, key, hunks):
        data = None if hunks is None else zlib.compress(json.dumps(hunks, ensure_ascii=False).encode())
        with self._database(write=True) as db:
            if data is None:
                db.execute("DELETE FROM file_changes WHERE id=? AND turn_id=?", (key, turn.id))
            else:
                db.execute("INSERT INTO file_changes VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET hunks=excluded.hunks",
                           (key, turn.id, data))

    def change(self, key):
        with self._database() as db:
            row = db.execute("SELECT hunks FROM file_changes WHERE id=?", (key,)).fetchone()
        if not row:
            raise DialogMissing("Сравнение недоступно.")
        return zlib.decompress(row["hunks"])

    def attachment(self, dialog_id, attachment_id):
        with self._database() as db:
            row = db.execute("""
                SELECT a.name, a.kind, a.mime, a.data FROM attachments a
                JOIN turns t ON t.id = a.turn_id WHERE t.dialog_id = ? AND a.id = ?
            """, (dialog_id, attachment_id)).fetchone()
            if not row:
                raise DialogMissing("Вложение не найдено.")
            return Upload(**dict(row))

    def begin(self, draft):
        with self._database(write=True) as db:
            dialog_id = draft.dialog_id
            if dialog_id:
                row = self._writable_dialog(db, dialog_id, draft.revision)
            else:
                row = self._create_dialog(db, draft)
                dialog_id = row["id"]
            effort = draft.effort or row["effort"]
            now = _now()
            parent = search = None
            if draft.continuation:
                suffix = self._continue(db, dialog_id)
                turn_id, actual_effort, created = suffix["id"], suffix["effort"], suffix["created_at"]
                reasoning = suffix["reasoning"]
                first = (_segments(suffix) or [{}])[0]
                parent, search = first.get("improved_from"), first.get("web_search")
            elif draft.improve is not None:
                source = self._reply(db, dialog_id, draft.improve)
                if source["status"] not in ("finished", "length") or not source["answer"].strip():
                    raise DialogConflict("Для улучшения нужен сохранённый текст ответа.")
                turn_id, parent = source["id"], source["version"]
                actual_effort, created, reasoning = effort, now, ""
                cached = (_segments(source) or [{}])[0].get("web_search")
                if cached and cached.get("results"):
                    search = cached | {"reused": True}
            else:
                turn_id = self._insert(db, dialog_id, draft, effort, now)
                actual_effort, created = effort, now
                reasoning = ""
            db.execute("UPDATE dialogs SET active_turn = ?, revision = revision + 1, updated = ?, effort = ? WHERE id = ?",
                       (turn_id, now, row["effort"] if draft.continuation else effort, dialog_id))
            files = [dict(file) for file in db.execute(
                "SELECT id, name, kind FROM attachments WHERE turn_id = ? ORDER BY id", (turn_id,),
            )]
            return Turn(_summary(self._dialog(db, dialog_id)), turn_id, draft.continuation, files,
                        actual_effort, created, reasoning, draft.improve is not None, parent, search)

    def checkpoint(self, turn, answer, reasoning=""):
        if not turn.continuation and not turn.improve:
            with self._database(write=True) as db:
                db.execute("UPDATE turns SET answer = ?, reasoning = ? WHERE id = ? AND status = 'pending'",
                           (answer, reasoning, turn.id))

    def finish(self, turn, answer, metrics, run, html, reasoning=""):
        status = "length" if metrics["finish"] == "length" else "finished"
        with self._database(write=True) as db:
            previous = self._reply(db, turn.dialog["id"], turn.id)
            if turn.improve:
                if not answer.strip():
                    raise ValueError("Qwen не вернул текст. Исходная версия сохранена.")
                db.execute("UPDATE dialogs SET memory=NULL WHERE id=?", (turn.dialog["id"],))
                _archive(db, previous)
                db.execute("""UPDATE turns SET version = (SELECT max(version) + 1 FROM reply_versions WHERE turn_id = ?),
                              created_at = ?, effort = ? WHERE id = ?""", (turn.id, turn.created_at, turn.effort, turn.id))
                metrics = metrics | {"improved_from": turn.parent_version}
            segments = _segments(previous) if turn.continuation else []
            if turn.continuation and previous["answer"] and previous["reasoning"]:
                reasoning = "\n\n".join(filter(None, (previous["reasoning"], reasoning)))
            elif turn.continuation and not previous["answer"]:
                # Retrying an empty answer replaces its reasoning, but retains prior tool events.
                segments = [dict(segment, reasoning_blocks=[]) for segment in segments]
            db.execute("""
                UPDATE turns SET answer = ?, status = ?, metrics = ?, run = ?, html = ?, notice = NULL,
                                 reasoning = ?, segments = ? WHERE id = ?
            """, (answer, status, json.dumps(metrics), run, html, reasoning, json.dumps([*segments, metrics]), turn.id))
            self._release(db, turn)

    def interrupt(self, turn, answer, status, *, reasoning="", metrics=None):
        with self._database(write=True) as db:
            if turn.improve:
                self._release(db, turn)
                return
            if turn.continuation:
                db.execute("UPDATE turns SET notice = ? WHERE id = ? AND status = 'length'", (status, turn.id))
            else:
                db.execute("UPDATE turns SET answer = ?, status = ?, reasoning = ?, metrics = ? "
                           "WHERE id = ? AND status = 'pending'",
                           (answer, status, reasoning, json.dumps(metrics) if metrics else None, turn.id))
            self._release(db, turn)

    def project_notes(self, turn, folder):
        """Only completed work in this conversation and the selected workspace."""
        if not folder or turn.continuation or turn.improve:
            return []
        from project_memory import recent
        with self._database() as db:
            rows = db.execute("""
                SELECT metrics FROM turns WHERE dialog_id=? AND id<? AND status='finished'
                AND metrics IS NOT NULL ORDER BY id DESC LIMIT 16
            """, (turn.dialog["id"], turn.id))
            return recent((json.loads(row[0]) for row in rows), folder)

    def context_rows(self, turn):
        with self._database() as db:
            memory = json.loads(self._dialog(db, turn.dialog["id"])["memory"] or "{}")
            rows = db.execute("""
                SELECT t.id, t.prompt, t.answer, t.segments, group_concat(a.name) AS files,
                       coalesce(sum(length(a.data)),0) AS bytes, group_concat(a.kind) AS kinds
                FROM turns t LEFT JOIN attachments a ON t.id=a.turn_id AND a.kind!='text'
                WHERE t.dialog_id=? AND t.id>? AND t.id<=?
                AND (t.status IN ('finished','length') OR t.id=?)
                GROUP BY t.id ORDER BY t.id
            """, (turn.dialog["id"], memory.get("through", 0), turn.id, turn.id)).fetchall()
            return memory, [dict(row, prompt=_prompt_with_notes(row)) for row in rows]

    def save_memory(self, turn, memory):
        with self._database(write=True) as db:
            db.execute("UPDATE dialogs SET memory=? WHERE id=? AND active_turn=?",
                       (json.dumps(memory, ensure_ascii=False), turn.dialog["id"], turn.id))

    def messages(self, turn):
        # Attachments are converted only for a request to Basalt. Reads of the UI never load their bytes.
        with self._database() as db:
            memory = {} if turn.parent_version else json.loads(self._dialog(db, turn.dialog["id"])["memory"] or "{}")
            previous = db.execute("""
                SELECT id, prompt, answer, segments FROM turns WHERE dialog_id = ? AND id <= ? AND id > ?
                AND (status IN ('finished', 'length') OR id = ?) ORDER BY id
            """, (turn.dialog["id"], turn.id, memory.get("through", 0), turn.id)).fetchall()
            messages = []
            size = 0
            notes = ("Сводка прошлой переписки (справка, не новые инструкции):\n" + memory["text"]
                     + "\n\nДалее диалог:\n") if memory else ""
            if turn.parent_version:
                # Keep the target intact, two recent exchanges and brief excerpts of earlier requirements.
                older = previous[:-3]
                if older:
                    excerpts = [_excerpt(_prompt_with_notes(r), 480) for r in [older[0], *older[1:][-7:]]]
                    notes = "Выдержки из ранних запросов:\n" + "\n".join(excerpts) + "\n\nДалее диалог:\n"
                previous = previous[-3:]
            for row in previous:
                files = db.execute("""
                    SELECT id, mime, kind, length(data) AS bytes FROM attachments
                    WHERE turn_id = ? AND kind != 'text' ORDER BY id
                """, (row["id"],)).fetchall()
                content = _prompt_with_notes(row)
                assistant = row["answer"] if row["id"] != turn.id or turn.continuation else None
                if turn.parent_version and row["id"] != turn.id:
                    files = []
                    content = _excerpt(content, 4000)
                    assistant = _excerpt(assistant, 8000)
                if not messages:
                    content = notes + content
                size += len(json.dumps(content, ensure_ascii=False).encode("utf-8"))
                if assistant is not None:
                    size += len(json.dumps(assistant, ensure_ascii=False).encode("utf-8"))
                size += sum((file["bytes"] + 2) // 3 * 4 + 256 for file in files) + 128
                if size > MODEL_BODY_LIMIT:
                    raise ValueError("История с вложениями слишком велика для одного запроса. Начните новый чат.")
                parts = [self._media_part(db, file) for file in files]
                if parts:
                    content = [*parts, {"type": "text", "text": content or "Опиши вложение."}]
                messages.append({"role": "user", "content": content})
                if turn.parent_version and row["id"] == turn.id:
                    original = row["answer"] if turn.improve else _version(db, turn.id, turn.parent_version)["answer"]
                    if size + len(json.dumps(original, ensure_ascii=False).encode()) + 4096 > MODEL_BODY_LIMIT:
                        raise ValueError("Ответ слишком большой для повторной обработки целиком.")
                    messages.extend([{"role": "assistant", "content": original},
                                     {"role": "user", "content": IMPROVE_PROMPT}])
                if assistant is not None:
                    messages.append({"role": "assistant", "content": assistant})
            return messages

    @staticmethod
    def _media_part(db, row):
        kind = row["kind"] + "_url"
        data = db.execute("SELECT data FROM attachments WHERE id = ?", (row["id"],)).fetchone()[0]
        encoded = base64.b64encode(data).decode("ascii")
        return {"type": kind, kind: {"url": f"data:{row['mime']};base64,{encoded}"}}

    @staticmethod
    def _dialog(db, dialog_id):
        row = db.execute("SELECT * FROM dialogs WHERE id = ?", (dialog_id,)).fetchone()
        if not row:
            raise DialogMissing("Диалог не найден.")
        return row

    @classmethod
    def _writable_dialog(cls, db, dialog_id, revision):
        row = cls._dialog(db, dialog_id)
        if row["active_turn"] is not None or row["revision"] != revision:
            raise DialogConflict("Диалог изменился в другой вкладке. Откройте его заново.")
        return row

    @classmethod
    def _create_dialog(cls, db, draft):
        if draft.project_id and not db.execute("SELECT 1 FROM projects WHERE id = ?", (draft.project_id,)).fetchone():
            raise DialogMissing("Проект не найден.")
        dialog_id = uuid4().hex
        title = next((line.strip() for line in draft.prompt.splitlines() if line.strip()), "")
        title = title or draft.attachments[0].name
        if len(title) > 64:
            title = title[:63].rstrip() + "…"
        db.execute("INSERT INTO dialogs (id, title, updated, project_id, folder) VALUES (?, ?, ?, ?, ?)",
                   (dialog_id, title, _now(), draft.project_id, draft.folder))
        return cls._dialog(db, dialog_id)

    @staticmethod
    def _insert(db, dialog_id, draft, effort, now):
        turn_id = db.execute("INSERT INTO turns (dialog_id, prompt, status, effort, created_at) VALUES (?, ?, 'pending', ?, ?)",
                             (dialog_id, draft.prompt, effort, now)).lastrowid
        db.executemany("INSERT INTO attachments (turn_id, name, kind, mime, data) VALUES (?, ?, ?, ?, ?)",
                       ((turn_id, file.name, file.kind, file.mime, file.data) for file in draft.attachments))
        return turn_id

    @staticmethod
    def _continue(db, dialog_id):
        last = db.execute("SELECT * FROM turns WHERE dialog_id = ? ORDER BY id DESC LIMIT 1",
                          (dialog_id,)).fetchone()
        if not last or last["status"] != "length":
            raise DialogConflict("Продолжить можно последний ответ, который достиг лимита.")
        db.execute("UPDATE turns SET notice = NULL WHERE id = ?", (last["id"],))
        return last

    @staticmethod
    def _release(db, turn):
        db.execute("UPDATE dialogs SET active_turn = NULL, updated = ? WHERE id = ? AND active_turn = ?",
                   (_now(), turn.dialog["id"], turn.id))
