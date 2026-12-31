from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from assistant_run import AssistantRun
from dialog_requests import Draft
from dialogs import DialogStore
from project_memory import recent, workspace_key


class MemoryTest(unittest.TestCase):
    def test_scoped_journal(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            store = DialogStore(root / "test.db")
            project = store.create_project("demo")["id"]
            store.set_folder("project", project, None, str(root))
            a = store.begin(Draft(None, 0, "edit", 512, False, (), project))
            agent = AssistantRun(1, [{"role": "user", "content": "edit"}], 512, a,
                                 root, False, 12000, lambda event: None)
            agent.actions = [{"name": "write_file", "path": "index.html"},
                             {"name": "browser", "operation": "click", "shot": "unused"}]
            agent.plan = [{"title": "demo", "result": "<tool_call>"}]
            metrics = agent._metrics([]) | {"finish": "stop"}
            store.finish(a, "ok", metrics, "", False)
            b = store.begin(Draft(a.dialog["id"], 1, "check", 512, False, ()))
            notes = store.project_notes(b, root)
            self.assertEqual(notes[0]["edited"], ["index.html"])
            self.assertEqual(notes[0]["browser"], [{"action": "click", "error": False}])
            self.assertEqual(store.project_notes(b, root/"other"), [])
            another = store.begin(Draft(None, 0, "other", 512, False, (), project))
            self.assertEqual(store.project_notes(another, root), [])
            agent = AssistantRun(1, [{"role": "user", "content": "check"}], 512, b,
                                 root, False, 12000, lambda event: None, project_notes=notes)
            self.assertEqual(agent.messages[1]["role"], "user")
            self.assertNotIn("<tool_call>", agent.messages[1]["content"])
            self.assertNotIn("unused", agent.messages[1]["content"])

    def test_no_external_or_failed_writes(self):
        record = {"workspace_key": workspace_key("demo"), "actions": [
            {"name": "edit_file", "path": "failed", "error": "failure"},
            {"name": "write_file", "path": "../outside"}]}
        self.assertEqual(recent([record], "demo"), [])
