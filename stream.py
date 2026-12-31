"""Measure a streamed request using the same events the browser displays."""

import json
from time import perf_counter


def event_lines(connection):
    for line in connection:
        if line.startswith(b"data: "):
            data = line[6:].strip()
            if data == b"[DONE]":
                return
            yield json.loads(data)
    raise RuntimeError("Поток Basalt завершился без [DONE]")


class Completion:
    def __init__(self):
        self.started = perf_counter()
        self.first_output_at = None
        self.last_output_at = None
        self.parts = []
        self.usage = {}
        self.timings = {}
        self.finish = None

    def accept(self, event):
        if event.get("error"):
            raise RuntimeError(str(event["error"]))
        choices = event.get("choices", [])
        text = None
        if choices:
            choice = choices[0]
            delta = choice.get("delta") or {}
            text = choice.get("text") if "text" in choice else delta.get("content")
            if text or delta.get("reasoning_content"):
                self.last_output_at = perf_counter()
                if self.first_output_at is None:
                    self.first_output_at = self.last_output_at
            if text:
                self.parts.append(text)
            self.finish = choice.get("finish_reason") or self.finish
        self.usage = event.get("usage") or self.usage
        self.timings = event.get("timings") or self.timings
        return text

    @property
    def text(self):
        return "".join(self.parts)

    @property
    def ttft_ms(self):
        if self.first_output_at is not None:
            return round(1000 * (self.first_output_at - self.started))
        return None

    def _decode_rate(self, generated):
        if (rate := self.timings.get("predicted_per_second")) is not None:
            return rate, False
        decode_ms = self.timings.get("decode_ms") or self.timings.get("predicted_ms")
        if decode_ms:
            return round(1000 * self.timings.get("predicted_n", generated) / decode_ms, 1), False
        if generated > 1 and self.first_output_at is not None:
            elapsed = self.last_output_at - self.first_output_at
            if elapsed > 0:
                return round((generated - 1) / elapsed, 1), True
        return None, False

    def metrics(self):
        prompt = self.usage.get("prompt_tokens", 0)
        cached = (self.usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
        generated = self.usage.get("completion_tokens", 0)
        prefill = self.timings.get("prompt_per_second")
        if prefill is None and (prompt_ms := self.timings.get("prompt_ms")):
            newly_read = self.timings.get("prompt_n", prompt - cached)
            prefill = round(1000 * newly_read / prompt_ms, 1)
        decode, estimated = self._decode_rate(generated)
        return {
            "ttft_ms": self.ttft_ms,
            "elapsed_ms": round(1000 * (perf_counter() - self.started)),
            "input_tokens": prompt, "output_tokens": generated, "cached_tokens": cached,
            "reasoning_tokens": (self.usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
            "prefill_tps": prefill, "decode_tps": decode, "decode_tps_estimated": estimated,
            "finish": self.finish, "engine_timings": self.timings,
        }
