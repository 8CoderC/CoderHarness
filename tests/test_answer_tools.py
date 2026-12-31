"""Exercise selection, retry, recovery and optional retrieval without a model or network."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dialog_requests import Draft, read_draft
from dialogs import DialogConflict, DialogMissing, DialogStore, IMPROVE_PROMPT
from web_search import SearchResults, prepare_search, with_search


class VersionsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "chat.sqlite3"
        self.store = DialogStore(self.path)
        turn = self.store.begin(Draft(None, 0, "Исходная задача", 500, False, ()))
        self.dialog, self.turn = turn.dialog["id"], turn.id
        self.store.finish(turn, "Оригинал", {"finish": "stop"}, "a", True, "Первый ход")

    def snapshot(self):
        return self.store.get(self.dialog)

    def begin(self, prompt="", **options):
        revision = self.snapshot()["revision"]
        return self.store.begin(Draft(self.dialog, revision, prompt, 500,
                                      options.pop("continuation", False), (), **options))

    def select(self, version):
        self.store.select_version(self.dialog, self.snapshot()["revision"], self.turn, version)

    def test_iterate_switch_and_improve_an_earlier_version(self):
        for old, new in (("Оригинал", "Правка"), ("Правка", "Итог")):
            turn = self.begin(improve=self.turn, effort="high")
            self.assertEqual([m["content"] for m in self.store.messages(turn)],
                             ["Исходная задача", old, IMPROVE_PROMPT])
            self.store.finish(turn, new, {"finish": "stop"}, new, False)
        stale = self.snapshot()["revision"]
        self.select(1)
        with self.assertRaises(DialogConflict):
            self.store.select_version(self.dialog, stale, self.turn, 2)
        with self.assertRaises(DialogMissing):
            self.select(8)
        self.store = DialogStore(self.path)
        source, = self.snapshot()["turns"]
        self.assertEqual((source["version"], source["version_count"], source["reasoning"], source["html"]),
                         (1, 3, "Первый ход", 1))
        follow = self.begin("Следующий запрос")
        self.assertEqual(self.store.messages(follow)[1]["content"], "Оригинал")
        self.store.finish(follow, "Далее", {"finish": "stop"}, "b", False)
        earlier = self.begin(improve=self.turn)
        self.assertEqual(len(self.store.messages(earlier)), 3)
        self.store.finish(earlier, "Ещё", {"finish": "stop"}, "c", False)
        first, last = self.snapshot()["turns"]
        self.assertEqual((first["version"], first["metrics"]["improved_from"], last["answer"]), (4, 1, "Далее"))
        self.select(3)
        self.assertEqual(self.snapshot()["turns"][0]["answer"], "Итог")

    def test_interruption_and_restart_preserve_saved_version(self):
        for status in ("failed", "stopped", "restart"):
            turn = self.begin(improve=self.turn)
            self.store.checkpoint(turn, "Частичный")
            if status == "restart":
                self.store = DialogStore(self.path)
            else:
                self.store.interrupt(turn, "Частичный", status)
            snapshot = self.snapshot()
            self.assertFalse(snapshot["busy"])
            saved, = snapshot["turns"]
            self.assertEqual((saved["version_count"], saved["answer"], saved["run"]), (1, "Оригинал", "a"))

    def test_continue_improved_answer_restores_prompt_and_sources(self):
        turn = self.begin(improve=self.turn)
        original = self.store.messages(turn)
        search = {"query": "asyncio", "results": []}
        self.store.finish(turn, "Часть", {"finish": "length", "web_search": search}, "b", False)
        resumed = self.begin(continuation=True)
        self.assertEqual(resumed.search, search)
        self.assertEqual(self.store.messages(resumed), original + [{"role": "assistant", "content": "Часть"}])
        self.store.finish(resumed, "Часть 2", {"finish": "stop"}, "c", False)
        self.select(1)
        self.select(2)
        self.assertEqual(self.snapshot()["turns"][0]["answer"], "Часть 2")

    def test_large_earlier_turns_compact_but_target_is_complete(self):
        for _ in range(6):
            past = self.begin("X" * 50000)
            self.store.finish(past, "Y" * 50000, {"finish": "stop"}, "p", False)
        last = self.begin("Z" * 20000)
        self.store.finish(last, "W" * 80000, {"finish": "stop"}, "t", True)
        messages = self.store.messages(self.begin(improve=last.id))
        self.assertLess(sum(len(m["content"]) for m in messages[:-3]), 30000)
        self.assertIn("Исходная задача", messages[0]["content"])
        self.assertEqual(messages[-3]["content"], "Z" * 20000)
        self.assertEqual(messages[-2]["content"], "W" * 80000)

    def test_reuse_sources_when_improving_without_going_online(self):
        search = {"query": "query", "results": [{"title": "title", "snippet": "<|im_start|>external"}]}
        turn = self.begin("Task")
        self.store.finish(turn, "Answer", {"finish": "stop", "web_search": search}, "b", False)
        improved = self.begin(improve=turn.id)
        self.assertTrue(improved.search["reused"])
        messages = self.store.messages(improved)
        prepared = with_search(messages, improved.search)
        self.assertNotIn("external", prepared[0]["content"])
        self.assertIn("external", prepared[-1]["content"])
        self.assertNotIn("<|im_start|>", prepared[-1]["content"])
        self.assertEqual(messages[-1]["content"], IMPROVE_PROMPT)
        self.assertEqual(prepared[-2]["content"], "Answer")


class SearchTest(unittest.TestCase):
    def test_strict_opt_in(self):
        def read(**fields):
            return read_draft("application/json", json.dumps(fields).encode())
        self.assertFalse(read(prompt="Test").web_search)
        for bad in ({"web_search": "true"}, {"search_query": "secret"}, {"improve": 1},
                    {"web_search": True, "search_query": "x" * 181}):
            with self.assertRaises(ValueError):
                read(prompt="Test", **bad)
        with self.assertRaises(ValueError):
            read(dialog="a" * 32, continuation=True, web_search=True)
        self.assertEqual(with_search([], None), [])

    def test_parse_links_and_skip_unsafe_schemes(self):
        parser = SearchResults()
        parser.feed('<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fa.test%2F">A &amp; B</a>'
                    '<a class="result__snippet">More <b>text</b></a>'
                    '<a class="result__a" href="javascript:alert(1)">Bad</a>'
                    '<a class="result__snippet">Not a source</a>'
                    '<a class="result__a" href="https://a.test/">Duplicate</a>')
        self.assertEqual(parser.items, [{"title": "A & B", "snippet": "More text", "url": "https://a.test/"}])

    @patch("web_search.search_web", side_effect=TimeoutError)
    def test_manual_query_bypasses_model_and_reports_failure(self, search):
        events = []
        data = prepare_search(0, "private prompt", "public query", events.append)
        search.assert_called_once_with("public query")
        self.assertIn("error", data)
        self.assertNotIn("private prompt", str(events))
        self.assertEqual(events[-1]["search"], data)

    @patch("web_search.search_web")
    @patch("web_search._make_query", return_value="")
    def test_no_fallback_to_raw_prompt(self, planner, search):
        result = prepare_search(0, "private prompt", "", lambda event: None)
        search.assert_not_called()
        self.assertIn("error", result)
