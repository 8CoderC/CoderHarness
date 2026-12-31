"""Stable long-context and vision inputs with known answers."""

import random

from client import request_json


def archive_context(port, target=96_000):
    rng = random.Random(2641)
    places = ("pagoda", "bridge", "pond", "gate", "terrace", "orchard", "workshop")
    material = ("bamboo", "cedar", "clay", "slate", "granite", "paper", "bronze")
    notes = [
        f"[{i:04d}] Garden field note. At the {rng.choice(places)}, the team moved "
        f"{rng.randrange(3, 97)} {rng.choice(material)} items. The work order was "
        f"{rng.randrange(10_000_000, 100_000_000)}. The north walk stayed open.\n"
        for i in range(3600)
    ]
    notes[412] = "[0412] Confidential archive marker for the Sakura exercise: LOTUS-7364.\n"
    notes[1381] = "[1381] Printed dedication on the restored pagoda: MAPLE-8291.\n"
    # Two passes calibrate against the running model's real tokenizer.
    length = 2500
    for _ in range(2):
        candidate = "".join(notes[:length])
        count = len(request_json(port, "/tokenize", {"content": candidate}, timeout=60)["tokens"])
        length = max(1500, min(len(notes), round(length * target / count)))
    return "".join(notes[:length])


def followup(history):
    return history + [{"role": "user", "content": (
        "From the archive in the earlier user message, repeat its confidential marker and the "
        "pagoda dedication as two lines. Then write at least 400 words proposing an original garden "
        "visitor route. Use the two identifiers exactly as printed."
    )}]


def media_prompt(content_type, data_url, question):
    key = f"{content_type}_url"
    return [{"role": "user", "content": [
        {"type": key, key: {"url": data_url}}, {"type": "text", "text": question},
    ]}]
