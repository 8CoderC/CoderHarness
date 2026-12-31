import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from access import Access, Approvals
from assistant_run import AssistantRun
from dialog_requests import Draft, read_draft
from dialogs import Turn, DialogStore
from work_folder import Folder
from web_search import prepare_search


class ToolControlTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve()
        self.questions = []

    def run_write(self, mode, allow):
        def ask(request):
            self.questions.append(request)
            return allow
        agent = AssistantRun(0, [{"role": "user", "content": "Test"}], 100,
                             Turn({}, 1, False, [], "off", None), self.path, True, 1000,
                             lambda e: None, access=Access(mode, ask))
        agent._execute({"name": "write_file", "arguments": '{"path":"a.txt","content":"ok"}'})
        return agent

    def test_draft_default_and_unknown(self):
        self.assertEqual(read_draft("application/json", b'{"prompt":"a"}').access, "ask")
        with self.assertRaises(ValueError):
            read_draft("application/json", b'{"prompt":"a","access":"bogus"}')

    def test_denial_and_read_only(self):
        agent = self.run_write("read", True)
        self.assertIsNone(agent.browser)
        self.assertFalse(self.questions)
        self.run_write("ask", False)
        self.assertFalse((self.path / "a.txt").exists())
        self.assertEqual(self.questions[0]["content"], "ok")
        self.run_write("ask", True)
        self.assertEqual((self.path / "a.txt").read_text(), "ok")

    def test_auto_and_full(self):
        agent = self.run_write("auto", False)
        self.assertFalse(self.questions)
        agent._execute({"name": "edit_file", "arguments": '{"path":"a.txt","old":"ok","new":"bad"}'})
        self.assertEqual(self.questions[0]["old"], "ok")
        self.assertEqual((self.path / "a.txt").read_text(), "ok")
        self.assertFalse(agent.access.allow("write_file", {"path": "go.cmd"}, agent.folder))
        self.assertTrue(Access("full", None).allow("write_file", {}))
        with self.assertRaises(ValueError):
            Folder(self.path).resolve("../file.txt")

    @patch("web_search.search_web")
    def test_rejected_search(self, search):
        prepare_search(0, "", "private", lambda e: None, Access("ask", lambda req: False))
        search.assert_not_called()

    def test_decision_single_use_timeout_disconnect(self):
        approvals = Approvals()
        def respond(event):
            token = event["approval"]["token"]
            approvals.decide(token, True)
            with self.assertRaises(ValueError):
                approvals.decide(token, False)
        self.assertTrue(approvals.ask(respond, {}))
        with self.assertRaises(TimeoutError):
            approvals.ask(lambda e: None, {}, timeout=0)
        with self.assertRaises(BrokenPipeError):
            approvals.ask(lambda e: (_ for _ in ()).throw(BrokenPipeError()), {})
        self.assertFalse(approvals.pending)

    def test_archived_answers_survive_selection_and_reload(self):
        store = DialogStore(self.path / "history.db")
        first = store.begin(Draft(None, 0, "prompt", 500, False, ()))
        key = first.dialog["id"]
        store.finish(first, "original", {"finish": "stop"}, "", False)
        second = store.begin(Draft(key, 1, "second", 500, False, ()))
        store.finish(second, "later", {"finish": "stop"}, "", False)
        better = store.begin(Draft(key, 2, "", 500, False, (), improve=first.id))
        store.finish(better, "new", {"finish": "stop"}, "", False)
        before, after = DialogStore(store.path).get(key)["turns"]
        self.assertEqual(before["archives"], [{"version": 1, "answer": "original"}])
        self.assertEqual(after["answer"], "later")
        self.assertEqual(store.search("Original")[0]["id"], key)
        store.select_version(key, 3, first.id, 1)
        selected = store.get(key)["turns"][0]
        self.assertEqual(selected["archives"], [{"version": 2, "answer": "new"}])
        turn = store.begin(Draft(key, 4, "more", 500, False, ()))
        self.assertNotIn("new", json.dumps(store.messages(turn)))
