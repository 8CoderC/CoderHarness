import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from access import Access
from assistant_run import AssistantRun
from dialog_requests import Draft
from dialogs import DialogStore, DialogMissing
from file_changes import diff_lines


class FileChangesTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = DialogStore(self.root / "lab.db")
        self.turn = self.store.begin(Draft(None, 0, "Пример", 1024, False, ()))
        self.events = []
        self.run = AssistantRun(0, self.store.messages(self.turn), 1024, self.turn, self.root, False,
                                4096, self.events.append, access=Access("full", None),
                                save_change=lambda key, hunks: self.store.save_change(self.turn, key, hunks))

    def call(self, name, path="demo.py", **args):
        return self.run._execute({"name": name, "arguments": json.dumps(dict(args, path=path))})[0]

    def test_create_and_edit_across_reload(self):
        self.call("write_file", "src/main.rs", content="fn main() {\n}\n")
        self.call("edit_file", r"src\main.rs", old="}", new='    println!("Привет");\n}')
        item, = self.events[-2]["changes"]
        self.assertEqual((item["path"], item["created"], item["added"], item["removed"]), ("src/main.rs", True, 3, 0))
        self.assertNotIn("println", json.dumps(self.run._metrics([])))
        self.store.finish(self.turn, "ОК", self.run._metrics([]) | {"finish": "stop"}, None, False)
        db = DialogStore(self.store.path)
        saved, = db.get(self.turn.dialog["id"])["turns"][0]["metrics"]["changes"]
        self.assertEqual(saved, item)
        hunk, = json.loads(db.change(item["id"]))
        self.assertIn('+    println!("Привет");', hunk["lines"])
        key = self.turn.dialog["id"]
        better = db.begin(Draft(key, 1, "", 500, False, (), improve=self.turn.id))
        db.finish(better, "Версия 2", {"finish": "stop"}, None, False)
        self.assertEqual(db.get(key)["turns"][0]["archives"][0]["changes"], [item])
        db.select_version(key, 2, self.turn.id, 1)
        self.assertEqual(db.get(key)["turns"][0]["metrics"]["changes"], [item])

    def test_no_op_revert_failure_and_denial(self):
        (self.root / "demo.py").write_bytes(b"x\n")
        self.call("write_file", content="oops")
        self.assertFalse(self.run.changes.files)
        self.call("read_file")
        self.call("write_file", content="x\n")
        self.assertFalse(self.run.changes.files)
        self.call("edit_file", old="x", new="y")
        self.call("edit_file", old="y", new="z")
        info, = self.events[-2]["changes"]
        self.assertEqual((info["added"], info["removed"]), (1, 1))
        self.assertEqual(json.loads(self.store.change(info["id"]))[0]["lines"], "-x\n+z")
        self.call("write_file", content="x\n")
        self.assertEqual(self.events[-2]["changes"], [])
        with self.assertRaises(DialogMissing):
            self.store.change(info["id"])
        self.run.access = Access("ask", lambda _: False)
        self.call("write_file", content="denied")
        self.assertFalse(self.run.changes.files)

    def test_empty_new_file_and_line_endings(self):
        self.call("write_file", content="")
        info, = self.events[-2]["changes"]
        self.assertEqual((info["created"], info["added"], info["removed"]), (True, 0, 0))
        added, removed, hunks = diff_lines("test", "test\n")
        self.assertEqual((added, removed), (1, 1))
        self.assertIn("Нет перевода строки", hunks[0]["lines"])

    def test_hunks_keep_real_offsets(self):
        text = "".join(f"line {n}\n" for n in range(1, 101))
        a, d, hunks = diff_lines(text, text.replace("line 1\n", "").replace("line 95\n", "updated\n"))
        self.assertEqual((a, d, len(hunks)), (1, 2, 2))
        self.assertEqual((hunks[-1]["old"], hunks[-1]["new"]), (92, 91))
