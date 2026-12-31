"""Join the model's continuation to the existing answer at a verified overlap."""

import json
import re


ANCHOR_LENGTH = 32
MAX_PREAMBLE = 128
JOIN_ERROR = "Qwen не повторил конец предыдущего фрагмента. Попробуйте продолжить с большим лимитом токенов."


class Continuation:
    def __init__(self, prefix):
        self.prefix = prefix
        tail = prefix[-ANCHOR_LENGTH:]
        # Start at a word boundary when available. Keep trailing whitespace for the join.
        boundary = re.search(r"\s(?=\S)", tail)
        self.anchor = tail[boundary.end():] if boundary else tail.lstrip()
        self.pending = ""
        self.offset = None if self.anchor else 0

    def prompt(self):
        anchor = json.dumps(self.anchor, ensure_ascii=False)
        return (
            "Continue your previous assistant response from where it was cut off. "
            f"Start with exactly this quoted tail (decode it as a JSON string and omit the outer quotes): {anchor}. "
            "Immediately after that tail, write only the new continuation. Preserve every space, newline, and "
            "indentation at the join. If this is code, stay inside the current code and Markdown fence. "
            "Do not add a preamble or restart the answer."
        )

    def feed(self, text):
        if self.offset is not None:
            return text
        self.pending += text
        pending = self.pending
        start = pending.find(self.anchor)
        if 0 <= start <= MAX_PREAMBLE:
            self.offset = start + len(self.anchor)
            self.pending = ""
            return pending[self.offset:]
        if len(pending) >= MAX_PREAMBLE + len(self.anchor):
            raise RuntimeError(JOIN_ERROR)
        return ""

    def finish(self, text):
        if self.offset is None or (self.prefix and not text[self.offset:]):
            raise RuntimeError(JOIN_ERROR)
        return self.prefix + text[self.offset:]
