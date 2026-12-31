"""Exercise real Basalt event shapes and native continuation after thinking."""

import json
import unittest
from unittest.mock import patch

from chat_generation import Generation
from dialog_requests import read_draft
from stream import Completion


class GenerationProgressTest(unittest.TestCase):
    @patch("stream.perf_counter", side_effect=[10, 10.5, 16.5, 17])
    def test_first_token_includes_reasoning_and_final_rates_use_engine_measurements(self, _clock):
        result = Completion()
        result.accept({"choices": [{"delta": {"reasoning_content": "Думаю"}}]})
        result.accept({"choices": [{"delta": {"content": "Ответ"}}],
                       "usage": {"prompt_tokens": 200, "completion_tokens": 120},
                       "timings": {"prompt_per_second": 245.6, "predicted_per_second": 19.2,
                                   "prompt_ms": 500, "predicted_ms": 6000}})
        metrics = result.metrics()
        self.assertEqual(metrics["ttft_ms"], 500)
        self.assertEqual(metrics["prefill_tps"], 245.6)
        self.assertEqual(metrics["decode_tps"], 19.2)
        self.assertFalse(metrics["decode_tps_estimated"])

    @patch("stream.perf_counter", side_effect=[10, 14, 16, 18])
    def test_raw_completion_rate_excludes_prefill_and_terminal_wait(self, _clock):
        result = Completion()
        result.accept({"choices": [{"text": "Начало"}]})
        result.accept({"choices": [{"text": " конца"}]})
        result.accept({"choices": [{"text": "", "finish_reason": "stop"}],
                       "usage": {"completion_tokens": 41}})
        metrics = result.metrics()
        self.assertEqual(metrics["ttft_ms"], 4000)
        self.assertEqual(metrics["decode_tps"], 20)
        self.assertTrue(metrics["decode_tps_estimated"])

    def test_accepts_extended_output_budget_without_breaking_existing_api_callers(self):
        for value in (32, 4096, 131072):
            fields = json.dumps({"prompt": "Тест", "max_tokens": value}).encode()
            self.assertEqual(read_draft("application/json", fields).limit, value)
        with self.assertRaises(ValueError):
            read_draft("application/json", b'{"prompt":"Test","max_tokens":131073}')

    def test_separates_progress_reasoning_answer_and_usage(self):
        generation = Generation(8091, [{"role": "user", "content": "Два плюс два?"}], 128,
                                effort="low", progress=True)
        self.assertEqual(generation.payload["reasoning_effort"], "low")
        self.assertIs(generation.payload["return_progress"], True)
        progress = {"processed": 22, "total": 22, "cache": 0}
        events = [
            {"prompt_progress": progress, "choices": [{"delta": {"content": None}}]},
            {"choices": [{"delta": {"reasoning_content": "Складываю."}}]},
            {"choices": [{"delta": {"content": "Четыре."}, "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 22, "completion_tokens": 12,
                       "completion_tokens_details": {"reasoning_tokens": 8}}},
        ]
        lines = [b"data: " + json.dumps(event).encode() for event in events] + [b"data: [DONE]"]
        self.assertEqual(list(generation.events(lines)),
                         [{"progress": progress}, {"reasoning": "Складываю."}, {"text": "Четыре."}])
        self.assertEqual(generation.reasoning, "Складываю.")
        answer, metrics = generation.finish()
        self.assertEqual(answer, "Четыре.")
        self.assertEqual(metrics["reasoning_tokens"], 8)

    @patch("client.request_json")
    def test_native_continuation_restores_original_thought_before_answer(self, template):
        opening = "<|im_start|>assistant\n<think>"
        template.return_value = {"prompt": opening}
        history = [{"role": "user", "content": "Два плюс два?"}, {"role": "assistant", "content": "Че"}]
        generation = Generation(8091, history, 64, True, effort="xhigh", previous_reasoning="Складываю.")
        self.assertEqual(generation.path, "/v1/completions")
        self.assertEqual(generation.payload["prompt"], opening + "Складываю.</think>Че")
        self.assertEqual(template.call_args.args[2]["reasoning_effort"], "xhigh")
