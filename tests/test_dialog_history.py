"""Verify persisted history, binary attachments, and recovery of unfinished turns."""

from pathlib import Path
import sqlite3
import tempfile
import unittest

from dialog_requests import Draft, read_draft
from dialogs import DialogConflict, DialogMissing, DialogStore, Upload


class DialogHistoryTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "dialogs.sqlite3"
        self.store = DialogStore(self.database)

    def start(self, prompt="Проверка", files=()):
        return self.store.begin(Draft(None, 0, prompt, 32, False, files))

    def test_delete_one_chat_keeps_project_files_and_other_history(self):
        project = self.store.create_project("Демо")
        folder = Path(self.directory.name)
        original = folder / "example.txt"
        original.write_text("original")
        upload = Upload("test.png", "image", "image/png", b"image data")
        turn = self.store.begin(Draft(None, 0, "Удаляемый", 32, False, (upload,),
                                      folder=str(folder), project_id=project["id"]))
        key = turn.dialog["id"]
        with self.assertRaises(DialogConflict):
            self.store.delete(key, turn.dialog["revision"])
        self.store.save_shot(turn, "data:image/png;base64,iVBORw0KGgo=")
        self.store.save_change(turn, "a"*32, [{"lines": "+demo"}])
        self.store.save_preview("a"*32, "example.txt", "new")
        self.store.finish(turn, "Первый", {"finish": "stop"}, "", False)
        revision = self.store.get(key)["revision"]
        with self.assertRaises(DialogConflict):
            self.store.delete(key, revision - 1)
        edit = self.store.begin(Draft(key, revision, "", 32, False, (), improve=turn.id))
        self.store.finish(edit, "Другой ответ", {"finish": "stop"}, "", False)
        revision = self.store.get(key)["revision"]
        other = self.start("Остался", files=(upload,))
        self.store.finish(other, "Ответ", {"finish": "stop"}, "", False)
        self.store.delete(key, revision)
        with self.assertRaises(DialogMissing):
            self.store.get(key)
        self.assertEqual(self.store.search("Удаляемый"), [])
        self.assertEqual(self.store.projects()[0]["id"], project["id"])
        self.assertEqual(original.read_text(), "original")
        self.assertEqual(self.store.get(other.dialog["id"])["turns"][0]["answer"], "Ответ")
        with self.store._database() as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            for table in ("browser_shots", "file_changes", "file_previews", "reply_versions"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM attachments").fetchone()[0], 1)

    def test_shots_survive_restart_without_becoming_chat_attachments(self):
        first = self.start()
        key = self.store.save_shot(first, "data:image/png;base64,iVBORw0KGgo=")
        metrics = {"finish": "stop", "actions": [{"name": "browser", "shot": key}]}
        self.store.finish(first, "Готово", metrics, "", False)
        store = DialogStore(self.database)
        dialog = store.get(first.dialog["id"])
        self.assertFalse(dialog["turns"][0]["attachments"])
        self.assertEqual(store.shot(key), b"\x89PNG\r\n\x1a\n")
        with self.assertRaises(DialogMissing):
            store.shot("0" * 32)
        second = store.begin(Draft(dialog["id"], dialog["revision"], "Ещё", 512, False, ()))
        self.assertTrue(all(isinstance(msg["content"], str) for msg in store.messages(second)))

    def test_previews_current_legacy_and_frozen_new(self):
        turn = self.start()
        self.store.save_change(turn, 'a'*32, [{"lines":"+demo"}])
        self.store.finish(turn, "Готово", {"finish":"stop", "changes":[{"id":'a'*32, "path":"demo.html"}]}, "", False)
        self.assertEqual(self.store.preview('a'*32), ("demo.html", None, None))
        self.store.save_preview('a'*32, "demo.html", "<body>Снимок</body>")
        self.assertEqual(DialogStore(self.database).preview('a'*32)[2], "<body>Снимок</body>")
        with self.assertRaises(DialogMissing):
            self.store.preview('b'*32)

    def test_resume_limited_reply_with_media_after_restart(self):
        image = Upload("фигуры.png", "image", "image/png", b"\x89PNG\r\n\x00\xff")
        turn = self.start(files=(image,))
        self.store.finish(turn, "Первое ", {"finish": "length"}, "run-1", False)

        store = DialogStore(self.database)
        dialog = store.get(turn.dialog["id"])
        self.assertEqual(store.list()[0]["title"], "Проверка")
        self.assertEqual(dialog["turns"][0]["run"], "run-1")
        self.assertEqual(dialog["turns"][0]["status"], "length")
        stored_file = dialog["turns"][0]["attachments"][0]
        self.assertEqual(stored_file, {"id": stored_file["id"], "name": "фигуры.png", "kind": "image"})
        self.assertEqual(store.attachment(dialog["id"], stored_file["id"]), image)
        with self.assertRaises(DialogMissing):
            store.attachment("another-dialog", stored_file["id"])

        resumed = store.begin(Draft(dialog["id"], dialog["revision"], "", 512, True, ()))
        messages = store.messages(resumed)
        self.assertTrue(messages[0]["content"][0]["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertEqual(messages[1], {"role": "assistant", "content": "Первое "})
        store.finish(resumed, "Первое предложение.", {"finish": "stop"}, "run-2", True)
        result = store.get(dialog["id"])["turns"]
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["answer"], "Первое предложение.")
        self.assertEqual(result[0]["html"], 1)

    def test_restart_recovers_checkpoint_and_omits_interrupted_turn_from_model_context(self):
        turn = self.start()
        self.store.checkpoint(turn, "Часть ответа")
        reopened = DialogStore(self.database)
        snapshot = reopened.get(turn.dialog["id"])
        self.assertFalse(snapshot["busy"])
        self.assertEqual(snapshot["turns"][0]["answer"], "Часть ответа")
        self.assertEqual(snapshot["turns"][0]["status"], "stopped")
        next_turn = reopened.begin(Draft(snapshot["id"], snapshot["revision"], "Второй вопрос", 32, False, ()))
        self.assertEqual(reopened.messages(next_turn), [{"role": "user", "content": "Второй вопрос"}])

    def test_rejects_stale_revision_and_retains_prefix_on_cancelled_continuation(self):
        turn = self.start()
        self.store.finish(turn, "Сохранённая часть", {"finish": "length"}, "run", False)
        other = Draft(turn.dialog["id"], turn.dialog["revision"], "", 32, True, ())
        resumed = self.store.begin(other)
        with self.assertRaises(DialogConflict):
            self.store.begin(other)
        self.store.interrupt(resumed, "Этот суффикс не завершён", "stopped")
        snapshot = self.store.get(turn.dialog["id"])
        self.assertEqual(snapshot["turns"][0]["answer"], "Сохранённая часть")
        self.assertEqual(snapshot["turns"][0]["status"], "length")
        self.assertEqual(snapshot["turns"][0]["notice"], "stopped")
        with self.assertRaises(DialogConflict):
            self.store.begin(other)

    def test_browser_multipart_keeps_utf8_filename_and_original_bytes(self):
        binary = b"\x89PNG\r\n\xff\x00\r\n"
        payload = ('--boundary\r\nContent-Disposition: form-data; name="request"\r\n\r\n'
                   '{"prompt":"Слева"}\r\n'
                   '--boundary\r\nContent-Disposition: form-data; name="files"; filename="фигуры.png"\r\n'
                   'Content-Type: image/png\r\n\r\n').encode("utf-8") + binary + b"\r\n--boundary--\r\n"
        draft = read_draft("multipart/form-data; boundary=boundary", payload)
        self.assertEqual(draft.prompt, "Слева")
        self.assertEqual(draft.attachments, (Upload("фигуры.png", "image", "image/png", binary),))

    def test_project_effort_and_segment_metrics_survive_reopen(self):
        project = self.store.create_project("Unity")
        initial = self.store.begin(Draft(None, 0, "Тест", 32, False, (), project["id"], "high"))
        self.store.finish(initial, "Часть ", {"finish": "length", "output_tokens": 32}, "run-1", False, "Решение")
        settings = self.store.set_effort(initial.dialog["id"], initial.dialog["revision"], "off")
        continuation = self.store.begin(Draft(initial.dialog["id"], settings["revision"], "", 512, True, ()))
        self.assertEqual(continuation.effort, "high")
        self.assertEqual(continuation.reasoning, "Решение")
        self.store.finish(continuation, "Часть ответа.", {"finish": "stop", "output_tokens": 10}, "run-2", False)

        snapshot = DialogStore(self.database).get(initial.dialog["id"])
        self.assertEqual(snapshot["project_id"], project["id"])
        self.assertEqual(snapshot["effort"], "off")
        answer = snapshot["turns"][0]
        self.assertEqual(answer["created_at"], initial.created_at)
        self.assertEqual(answer["reasoning"], "Решение")
        self.assertEqual([segment["output_tokens"] for segment in answer["segments"]], [32, 10])

    def test_search_matches_saved_prompts_and_answers_in_selected_project(self):
        project = self.store.create_project("Unity")
        local = self.store.begin(Draft(None, 0, "Доклад\n\nПорог 50%", 32, False, (), project["id"]))
        self.store.finish(local, "Финальная правка", {"finish": "stop"}, "run-1", False)
        other = self.start("Обсуждаем правку")
        self.store.finish(other, "Порог 50%", {"finish": "stop"}, "run-2", False)

        self.assertEqual({row["id"] for row in self.store.search("ПОРОГ 50%")}, {local.dialog["id"], other.dialog["id"]})
        self.assertEqual([row["id"] for row in self.store.search("ФИНАЛЬНАЯ", project["id"])], [local.dialog["id"]])
        self.assertEqual(self.store.search("обсуждаем", project["id"]), [])
        self.assertEqual(self.store.search("Порог 50_"), [])

    def test_migrate_previous_dialog_without_inventing_creation_time(self):
        path = Path(self.directory.name) / "legacy.sqlite3"
        with sqlite3.connect(path) as db:
            db.executescript("""
                CREATE TABLE dialogs (id TEXT PRIMARY KEY, title TEXT, updated TEXT, revision INTEGER, active_turn INTEGER);
                CREATE TABLE turns (id INTEGER PRIMARY KEY, dialog_id TEXT, prompt TEXT, answer TEXT,
                                    status TEXT, notice TEXT, metrics TEXT, run TEXT, html INTEGER);
                INSERT INTO dialogs VALUES ('legacy', 'Старый чат', '2026-12-11T12:00:00+00:00', 1, NULL);
                INSERT INTO turns VALUES (1, 'legacy', 'Привет', 'Привет!', 'finished', NULL,
                                          '{"elapsed_ms": 100}', NULL, 0);
            """)
        try:
            snapshot = DialogStore(path).get("legacy")
            self.assertEqual(snapshot["effort"], "off")
            self.assertIsNone(snapshot["project_id"])
            self.assertEqual(snapshot["turns"][0]["answer"], "Привет!")
            self.assertIsNone(snapshot["turns"][0]["created_at"])
            self.assertEqual(snapshot["turns"][0]["segments"], [{"elapsed_ms": 100}])
        finally:
            db.close()
