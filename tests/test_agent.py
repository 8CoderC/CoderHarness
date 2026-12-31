"""Exercise the chat harness without a browser, network or loaded model."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from assistant_run import AssistantRun
from access import Access
from context_memory import compact_history
from dialog_requests import Draft, read_draft
from dialogs import DialogStore, Turn, DialogConflict
from work_folder import Folder


class AgentTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve()
        self.store = DialogStore(self.path / "lab.db")
        self.events = []
        self.agent = AssistantRun(8091, [{"role": "user", "content": "Задача"}], 512,
                                  Turn({}, 1, False, [], "off", None), self.path, False, 10000,
                                  self.events.append, access=Access("full", None))

    def test_folder_rejects_escape_and_secrets(self):
        folder = Folder(self.path)
        for name in ("../a", r"a\..\b", "c:relative", r"C:\other", r"\\remote\a", "a:b", ".env",
                     "con.txt", "secret.pem", ".git/config", "a./x", "nested/.. /x"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                folder.resolve(name)
        with self.assertRaises(ValueError):
            read_draft("application/json", json.dumps({"folder": str(self.path), "prompt": "a"}).encode())

    def test_file_conflict_and_links(self):
        f = Folder(self.path)
        f.write("a/b.txt", "один")
        self.assertIn("a/", f.listing())
        another = Folder(self.path)
        with self.assertRaises(ValueError):
            another.write("a/b.txt", "два")
        self.assertEqual(another.read("a/b.txt"), "один")
        f.write("a/b.txt", "три")
        with self.assertRaises(ValueError):
            another.write("a/b.txt", "два")
        self.assertEqual(f.read("a/b.txt"), "три")
        (self.path / "other.txt").hardlink_to(self.path / "a/b.txt")
        with self.assertRaises(ValueError):
            f.read("other.txt")

    def test_project_inheritance_disable_and_restore(self):
        key = self.store.create_project("Демо")["id"]
        self.store.set_folder("project", key, None, str(self.path))
        t = self.store.begin(Draft(None, 0, "a", 500, False, (), key))
        chat = t.dialog["id"]
        self.assertEqual(self.store.working_folder(t), str(self.path))
        with self.assertRaises(DialogConflict):
            self.store.set_folder("project", key, None, None)
        self.store.finish(t, "b", {"finish": "stop"}, "", False)
        self.store.set_folder("chat", chat, 1, "")
        t = self.store.begin(Draft(chat, 2, "c", 500, False, ()))
        self.assertFalse(self.store.working_folder(t))
        self.store.finish(t, "d", {"finish": "stop"}, "", False)
        self.store.set_folder("chat", chat, 3, None)
        self.store = DialogStore(self.store.path)
        t = self.store.begin(Draft(chat, 4, "e", 500, False, ()))
        self.assertEqual(self.store.working_folder(t), str(self.path))

    def test_unique_edit(self):
        f = Folder(self.path)
        f.write("file.js", "foo bar foo")
        with self.assertRaises(ValueError):
            f.edit("file.js", "foo", "oops")
        f.edit("file.js", "bar", "ok")
        self.assertEqual(f.read("file.js"), "foo ok foo")

    def test_ordered_plan_has_no_automatic_success(self):
        self.agent._plan("start_plan", {"steps": ["один", "два"]})
        with self.assertRaises(ValueError):
            self.agent._plan("complete_step", {"number": 2, "result": "готово"})
        self.agent._plan("complete_step", {"number": 1, "result": "сделал"})
        self.assertNotIn("result", self.agent.plan[1])

    @patch("chat_generation.response")
    def test_streamed_call_and_totals(self, connect):
        def response(chunks, reason, n):
            events = [{"choices": [{"delta": item}]} for item in chunks]
            events.append({"choices": [{"finish_reason": reason}], "usage": {
                "prompt_tokens": n, "completion_tokens": 21, "completion_tokens_details": {"reasoning_tokens": 3}}})
            from contextlib import nullcontext
            return nullcontext([b"data: " + json.dumps(e).encode() for e in events] + [b"data: [DONE]"])
        connect.side_effect = [
            response([{"reasoning_content": "Шаг"},
                      {"tool_calls": [{"id": "one", "index": 0, "function": {"name": "write_file"}}]},
                      {"tool_calls": [{"index": 0, "function": {"arguments": '{"path":"a.txt",'}}]},
                      {"tool_calls": [{"index": 0, "function": {"arguments": '"content":"ok"}'}}]}],
                     "tool_calls", 400),
            response([{"reasoning_content": "Вывод"}, {"content": "Готово"}], "stop", 500)]
        answer, metrics = self.agent.run(self.store.checkpoint)
        self.assertEqual((answer, self.agent.reasoning), ("Готово", "Шаг\n\nВывод"))
        self.assertEqual(metrics["reasoning_blocks"], [{"at": 0, "length": 3}, {"at": 1, "length": 5}])
        self.assertEqual((self.path / "a.txt").read_text(), "ok")
        self.assertEqual(metrics["reasoning_tokens"], 6)
        self.assertEqual(metrics["context_used"], 521)
        self.assertEqual(metrics["output_tokens"], 42)
        self.assertEqual(metrics["input_tokens"], 900)

    @patch("context_memory._summarize")
    def test_rolling_compaction_and_invalidation(self, summarize):
        summarize.side_effect = lambda port, text, cap, recent, emit, usage: "детали" if recent else "факты"
        chat = None
        for i in range(3):
            turn = self.store.begin(Draft(chat, i, str(i), 512, False, ()))
            chat = turn.dialog["id"]
            self.store.finish(turn, "Ответ", {"finish": "stop"}, "", False)
        now = self.store.begin(Draft(chat, 3, "Текущий запрос", 512, False, ()))
        self.assertIsNone(compact_history(self.store, now, 0, 4096, 512, self.events.append))
        compact_history(self.store, now, 0, 4096, 512, self.events.append, force=True)
        messages = self.store.messages(now)
        self.assertEqual(len(messages), 1)
        self.assertIn("факты", messages[0]["content"])
        self.assertIn("детали", messages[0]["content"])
        self.assertTrue(messages[0]["content"].endswith("Текущий запрос"))
        self.store.finish(now, "Итог", {"finish": "stop"}, "", False)
        self.store = DialogStore(self.store.path)
        self.assertEqual(len(self.store.get(chat)["turns"]), 4)
        next_turn = self.store.begin(Draft(chat, 4, "Далее", 512, False, ()))
        self.assertEqual(len(self.store.messages(next_turn)), 3)
        self.store.finish(next_turn, "Ответ", {"finish": "stop"}, "", False)
        improve = self.store.begin(Draft(chat, 5, "", 512, False, (), improve=turn.id))
        self.store.finish(improve, "Правка", {"finish": "stop"}, "", False)
        self.assertEqual(self.store.get(chat)["memory_through"], 0)
