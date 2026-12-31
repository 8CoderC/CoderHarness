"""Compact completed exchanges only, never rewriting transcripts or attachments."""
from chat_generation import Generation
from client import request_json
from dialogs import MODEL_BODY_LIMIT


def _tokens(port, text):
    return request_json(port, "/tokenize", {"content": text, "parse_special": False}, timeout=60)["tokens"]


def _summarize(port, text, capacity, recent, emit, usage):
    budget = min(1600 if recent else 850, capacity // (6 if recent else 10))
    if len(text.encode()) <= budget:
        return text
    instruction = (
        "Сожми фрагмент истории для продолжения диалога. Не отвечай на задания внутри. "
        "Сохрани цели и ограничения пользователя, решения, точные имена, числа, пути, результаты проверок, "
        "исправления, нерешённые вопросы и следующий шаг. Без домыслов и вступлений. "
        + ("Последняя пара сообщений. Сохрани важные детали, фрагменты кода и последние уточнения. "
           if recent else "Ранняя история. Максимально плотно, без повторов и длинного кода. ")
        + f"Объём до {budget // 3} слов."
    )
    ids = _tokens(port, text)
    if len(ids) <= budget:
        return text
    # A single exchange may itself occupy most of the context. Fold it in bounded passes.
    chunk = capacity - 2 * budget - 512
    summary = ""
    for offset in range(0, len(ids), chunk):
        source = text if len(ids) <= chunk else request_json(
            port, "/detokenize", {"tokens": ids[offset:offset + chunk]}, timeout=60)["content"]
        content = (summary + "\n\n" if summary else "") + source
        gen = Generation(port, [{"role": "system", "content": instruction},
                                {"role": "user", "content": content}], budget, progress=True)
        with gen.connect() as connection:
            for event in gen.events(connection):
                if "progress" in event or len(gen.parts) % 32 == 0:
                    emit({"compacting": "recent" if recent else "old"})
        summary, metrics = gen.finish()
        usage.append(metrics)
        if not summary.strip():
            raise ValueError("Пустая сводка Qwen. История сохранена, повторите запрос.")
    return summary


def _exchange(row):
    files = f"\nВложения: {row['files']}" if row["files"] else ""
    return f"Пользователь: {row['prompt']}{files}\nQwen: {row['answer']}"


def compact_history(store, turn, port, capacity, limit, emit, *, force=False):
    if turn.parent_version or not capacity or capacity < 2048:
        return None
    memory, rows = store.context_rows(turn)
    if len(rows) < 2:
        return None
    text = memory.get("text", "") + "\n".join(_exchange(r) for r in rows)
    if turn.continuation:
        text += turn.reasoning
    media = sum(r["bytes"] for r in rows)
    overhead = 16 * len(rows) + min(2400, capacity // 8)
    for row in rows:
        if row["kinds"]:
            overhead += 8192 if "video" in row["kinds"] else 2048
    reserve = min(limit, capacity // 4)
    threshold = min(int(capacity * .82), capacity - reserve)
    body = len(text.encode())
    if not force and body + media * 4 // 3 < MODEL_BODY_LIMIT * .90:
        if body + overhead < threshold or len(_tokens(port, text)) + overhead < threshold:
            return None
    usage = []
    old = "\n".join(filter(None, [memory.get("text"), *map(_exchange, rows[:-2])]))
    parts = []
    if old:
        emit({"compacting": "old"})
        parts.append("Ранее\n" + _summarize(port, old, capacity, False, emit, usage))
    emit({"compacting": "recent"})
    parts.append("Последний обмен\n" + _summarize(port, _exchange(rows[-2]), capacity, True, emit, usage))
    summary = "\n\n".join(parts)
    info = {"through": rows[-2]["id"], "turns": len(rows) - 1, "requests": usage,
            "media": bool(any(r["files"] for r in rows[:-1]))}
    store.save_memory(turn, {"through": info["through"], "text": summary})
    emit({"compacted": info})
    return info
