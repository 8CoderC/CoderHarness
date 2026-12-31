"""Generate a reply or continue it through the same Basalt streaming path."""

from client import chat_payload, raw_continuation, response
from continuation import Continuation
from stream import Completion, event_lines


class Generation:
    def __init__(self, port, messages, limit, continuation=False, *, effort="off", progress=False, previous_reasoning=""):
        self.port = port
        self.result = Completion()
        self.parts = []
        self.calls = {}
        self.thinking_start = None
        self.thinking_end = None
        self.reasoning_parts = []
        self.last_progress = {}
        self.effort = "xhigh" if effort == "improve3" else effort
        self.progress = progress
        self.prefix = ""
        self.overlap = None
        self.path, self.payload = self._prepare(messages, limit, continuation, previous_reasoning)

    def _prepare(self, messages, limit, continuation, previous_reasoning):
        if continuation:
            previous = messages[-1]
            if len(messages) < 2 or not isinstance(previous, dict) or previous.get("role") != "assistant":
                raise ValueError("Для продолжения нужен предыдущий ответ Qwen")
            self.prefix = previous.get("content")
            if not isinstance(self.prefix, str):
                raise ValueError("Предыдущий ответ Qwen должен быть текстом")
            if not self.prefix:
                messages = messages[:-1]
            elif raw := raw_continuation(self.port, messages, limit, effort=self.effort, reasoning=previous_reasoning):
                return "/v1/completions", raw
            else:
                self.overlap = Continuation(self.prefix)
                messages = [*messages, {"role": "user", "content": self.overlap.prompt()}]
        return "/v1/chat/completions", chat_payload(
            messages, max_tokens=limit, effort=self.effort, progress=self.progress,
        )

    def connect(self):
        return response(self.port, self.path, self.payload)

    def events(self, connection):
        for event in event_lines(connection):
            text = self.result.accept(event)
            if progress := event.get("prompt_progress"):
                self.last_progress = progress
                yield {"progress": progress}
            choices = event.get("choices") or []
            delta = (choices[0].get("delta") or {}) if choices else {}
            if reasoning := delta.get("reasoning_content"):
                self.thinking_start = self.thinking_start or self.result.last_output_at
                self.thinking_end = self.result.last_output_at
                self.reasoning_parts.append(reasoning)
                yield {"reasoning": reasoning}
            for part in delta.get("tool_calls") or []:
                fn = part["function"]
                call = self.calls.setdefault(part["index"], {
                    "id": part.get("id"), "type": "function",
                    "function": {"name": fn.get("name"), "arguments": ""},
                })
                fragment = fn.get("arguments") or ""
                call["function"]["arguments"] += fragment
                if fn.get("name"):
                    call["function"]["name"] = fn["name"]
                    yield {"calling": fn["name"]}
                if fragment:
                    yield {"tool_progress": True, "fragment": fragment}
            if text:
                suffix = self.overlap.feed(text) if self.overlap else text
                if suffix:
                    self.parts.append(suffix)
                    yield {"text": suffix}

    @property
    def reasoning(self):
        return "".join(self.reasoning_parts)

    def partial_metrics(self):
        metrics = self.result.metrics()
        metrics["reasoning_ms"] = self.reasoning_ms
        if not self.result.usage:
            metrics.update(input_tokens=self.last_progress.get("total"), output_tokens=None, cached_tokens=None)
        return metrics

    @property
    def reasoning_ms(self):
        return round((self.thinking_end - self.thinking_start) * 1000) if self.thinking_start else 0

    @property
    def answer(self):
        return self.prefix + "".join(self.parts)

    def finish(self):
        answer = self.overlap.finish(self.result.text) if self.overlap else self.answer
        metrics = self.result.metrics()
        metrics["reasoning_ms"] = self.reasoning_ms
        if not metrics["finish"]:
            raise RuntimeError("Basalt не сообщил причину завершения ответа.")
        if self.path == "/v1/completions":
            metrics["cached_tokens"] = None
            metrics["reasoning_tokens"] = 0
        return answer, metrics
