"""Local Basalt HTTP transport shared by the chat and benchmarks."""

from contextlib import contextmanager
import json
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen


QWEN4_REPLY_START = "<|im_start|>assistant\n<think></think>"
QWEN4_THINK_START = "<|im_start|>assistant\n<think>"
QWEN4_CONTROL_LITERAL = re.compile(r"<\||</?(?:think|tool_call|tool_response|tools|function|parameter)\b")


@contextmanager
def response(port, path, payload=None, timeout=180):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
    request = Request(f"http://127.0.0.1:{port}{path}", data=data,
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=timeout) as connection:
            yield connection
    except HTTPError as error:
        with error:
            detail = error.read(65536).decode(errors="replace")
        raise RuntimeError(f"Basalt HTTP {error.code}: {detail}") from error


def request_json(port, path, payload=None, timeout=10):
    with response(port, path, payload, timeout) as connection:
        return json.load(connection)


def chat_payload(messages, *, model="qwen4", max_tokens=8192, effort="off", progress=False):
    payload = {
        "model": model, "messages": messages, "max_tokens": max_tokens,
        "reasoning_effort": effort, "temperature": 0, "seed": 42,
        "stream": True, "stream_options": {"include_usage": True},
    }
    if progress:
        payload["return_progress"] = True
    return payload


def raw_continuation(port, messages, limit, *, effort="off", reasoning=""):
    """Use Qwen4's open assistant turn for text with ordinary tokenizer input."""
    for message in messages:
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or QWEN4_CONTROL_LITERAL.search(content):
            return None
    if QWEN4_CONTROL_LITERAL.search(reasoning):
        return None
    request = chat_payload(messages[:-1], max_tokens=limit, effort=effort)
    prompt = request_json(port, "/apply-template", request).get("prompt")
    opening = QWEN4_REPLY_START if effort == "off" else QWEN4_THINK_START
    if not isinstance(prompt, str) or not prompt.endswith(opening):
        return None
    if effort != "off":
        # The answer is already underway. Restore its completed thought before its exact prefix.
        prompt += reasoning + "</think>"
    return {name: request[name] for name in ("model", "max_tokens", "temperature", "seed", "stream")} | {
        "prompt": prompt + messages[-1]["content"],
    }
