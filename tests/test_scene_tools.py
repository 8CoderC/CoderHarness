from contextlib import nullcontext
import json
import unittest
from unittest.mock import patch

from access import Access
from assistant_run import AssistantRun, previous_html
from dialogs import Turn


def stream(delta, finish):
    chunks = [{"choices": [{"delta": delta}]}, {"choices": [{"finish_reason": finish}],
              "usage": {"prompt_tokens": 300, "completion_tokens": 40}}]
    return nullcontext([b"data: " + json.dumps(c).encode() for c in chunks] + [b"data: [DONE]"])


def call(name, arguments):
    return {"tool_calls": [{"index": 0, "id": "a", "function": {"name": name, "arguments": arguments}}]}


class SceneToolsTest(unittest.TestCase):
    def setUp(self):
        self.events, self.questions = [], []
        self.history = [{"role": "assistant", "content": "Текст\n~~~html\n<p>Пример</p>\n~~~"},
                        {"role": "user", "content": "Протестируй, покрути"}]
        self.agent = AssistantRun(0, self.history, 32768, Turn({}, 1, False, [], "xhigh", None), None,
                                  True, 110592, self.events.append, prompt=self.history[-1]["content"],
                                  access=Access("ask", self.questions.append))

    def test_previous_page_requires_approval_and_ignores_user_html(self):
        self.history.append({"role": "user", "content": "<html>Другое</html>"})
        self.assertEqual(previous_html(self.history), "<p>Пример</p>\n")
        self.assertEqual(previous_html([{"role": "assistant", "content": "<html>Тест</html>"}]), "<html>Тест</html>")
        with patch.object(self.agent.browser, "action") as action:
            self.agent._execute({"name": "browser", "arguments": '{"action":"open"}'})
            action.assert_not_called()
        self.assertEqual(self.questions[0]["content"], "<p>Пример</p>\n")
        self.assertIn("error", self.agent.actions[0])

    @patch("chat_generation.response")
    def test_retry_discards_truncated_action_without_replaying_plan(self, connect):
        connect.side_effect = [stream(call("start_plan", '{"steps":["Открыть","Проверить"]}'), "tool_calls"),
                               stream(call("browser", '{"action":"open","html":"'), "length"),
                               stream({"content": "Не удалось проверить."}, "stop")]
        answer, metrics = self.agent.run(lambda *args: None)
        self.assertEqual(answer, "Не удалось проверить.")
        self.assertTrue(metrics["testing"])
        self.assertEqual(len(metrics["plan"]), 2)
        self.assertEqual(metrics["output_tokens"], 120)
        self.assertFalse(metrics["actions"] or self.questions)
        first, second, third = [c.args[2] for c in connect.call_args_list]
        self.assertEqual(first["reasoning_budget_tokens"], 1536)
        self.assertEqual(second["reasoning_budget_tokens"], 1536)
        self.assertEqual(third["reasoning_effort"], "off")
        self.assertIn("tools", third)

    @patch("chat_generation.response")
    def test_small_budget_preserves_answer_room_and_fallback_is_bounded(self, connect):
        self.agent.limit = 512
        connect.side_effect = [stream({"reasoning_content": "Обдумываю"}, "length"),
                               stream(call("browser", "{"), "length"),
                               stream({"content": "Проверка не выполнена."}, "stop")]
        answer, metrics = self.agent.run(lambda *args: None)
        self.assertEqual(connect.call_args_list[0].args[2]["reasoning_budget_tokens"], 256)
        self.assertNotIn("tools", connect.call_args_list[-1].args[2])
        self.assertEqual(self.agent.reasoning, "Обдумываю")
        self.assertEqual(metrics["reasoning_blocks"], [{"at": 0, "length": 9}])
        self.assertEqual(answer, "Проверка не выполнена.")
        self.assertEqual(len(metrics["requests"]), 3)

    @patch("chat_generation.response")
    def test_partial_normal_answer_is_still_continuable(self, connect):
        connect.return_value = stream({"content": "Начало"}, "length")
        answer, metrics = self.agent.run(lambda *args: None)
        self.assertEqual((answer, metrics["finish"]), ("Начало", "length"))
        connect.assert_called_once()

    @patch("chat_generation.response")
    def test_plan_continues_past_24_and_stops_at_hard_limit(self, connect):
        self.agent._plan("start_plan", {"steps":["Страница", "Проверка"]})
        connect.side_effect = [stream(call("browser", '{"action":"screenshot"}'), "tool_calls")
                               for _ in range(64)] + [stream({"content":"Итог"}, "stop")]
        with patch.object(self.agent, "_execute", return_value=("Действие", None)):
            _, metrics = self.agent.run(lambda *args: None)
        self.assertEqual([e["extension"] for e in self.events if "extension" in e], [40, 56, 64])
        self.assertIn("tools", connect.call_args_list[24].args[2])
        self.assertNotIn("tools", connect.call_args_list[-1].args[2])
        self.assertEqual(len(metrics["requests"]), 65)

    def test_video_and_image_are_only_sent_for_the_next_observation(self):
        def action(fn):
            self.agent.clip = "data:video/webm;base64,AAAA"
            return "Проверка", "data:image/png;base64,AAAA"
        with patch.object(self.agent, "_execute", side_effect=action):
            self.agent._tools(call("browser","{}")["tool_calls"])
        media = self.agent.messages[-1]
        self.assertEqual([p["type"] for p in media["content"]], ["image_url","video_url","text"])
        self.assertEqual(media["content"][1]["max_frames"], 36)
        with patch.object(self.agent, "_execute", return_value=("Данные", None)):
            self.agent._tools(call("read_file","{}")["tool_calls"])
        self.assertIsInstance(media["content"], str)
