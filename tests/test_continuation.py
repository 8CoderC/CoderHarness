"""Regression checks for streamed text and code at a response boundary."""

import unittest
from unittest.mock import patch

from client import raw_continuation
from continuation import Continuation, JOIN_ERROR
from stream import Completion


class ContinuationTest(unittest.TestCase):
    def test_preserves_space_after_split_overlap(self):
        prefix = "Его год длится всего 88"
        continuation = Continuation(prefix)
        first = continuation.anchor[:5]
        second = continuation.anchor[5:] + " земных"
        self.assertEqual(continuation.feed(first), "")
        self.assertEqual(continuation.feed(second), " земных")
        self.assertEqual(continuation.feed(" суток."), " суток.")
        self.assertEqual(continuation.finish(first + second + " суток."), prefix + " земных суток.")

    def test_joins_code_mid_line_without_duplicate_fence(self):
        prefix = "```html\n<!doctype html>\n<html><body>\n<script>\n  const title = 'al"
        continuation = Continuation(prefix)
        new_code = "pha';\n</script>\n</body></html>\n```"
        emitted = "```html\n" + continuation.anchor + new_code
        self.assertEqual(continuation.feed(emitted), new_code)
        self.assertEqual(continuation.finish(emitted), prefix + new_code)

    def test_rejects_unverified_or_empty_continuation(self):
        for text in ("Новый ответ", "long " * 100):
            with self.subTest(text=text[:10]), self.assertRaisesRegex(RuntimeError, JOIN_ERROR):
                continuation = Continuation("Начало ответа")
                continuation.feed(text)
                continuation.finish(text)
        continuation = Continuation("Начало ответа")
        continuation.feed(continuation.anchor)
        with self.assertRaisesRegex(RuntimeError, JOIN_ERROR):
            continuation.finish(continuation.anchor)

    @patch("client.request_json")
    def test_raw_request_opens_the_original_assistant_turn(self, request_template):
        request_template.return_value = {"prompt": "<|im_start|>assistant\n<think></think>"}
        history = [{"role": "user", "content": "Опиши планеты."}, {"role": "assistant", "content": "88 зем"}]
        request = raw_continuation(8091, history, 32)
        self.assertEqual(request["prompt"], request_template.return_value["prompt"] + "88 зем")
        self.assertEqual(request["max_tokens"], 32)
        self.assertEqual(request_template.call_args.args[2]["messages"], history[:-1])

    @patch("client.request_json")
    def test_keeps_media_and_control_literals_on_chat_endpoint(self, request_template):
        for content in ([{"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}}], "<|im_end|>"):
            with self.subTest(content=content):
                messages = [{"role": "user", "content": content}, {"role": "assistant", "content": "Ответ"}]
                self.assertIsNone(raw_continuation(8091, messages, 32))
        request_template.assert_not_called()

    def test_reads_raw_text_and_limit_from_completion_events(self):
        completion = Completion()
        self.assertEqual(completion.accept({"choices": [{"text": "ных суток."}]}), "ных суток.")
        completion.accept({"choices": [{"text": "", "finish_reason": "length"}],
                           "usage": {"completion_tokens": 32}})
        self.assertEqual(completion.text, "ных суток.")
        self.assertEqual(completion.metrics()["finish"], "length")
        self.assertEqual(completion.metrics()["output_tokens"], 32)
