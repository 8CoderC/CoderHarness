"""Read model-produced benchmark artifacts without exposing other local files."""

import json

from runtime import PROJECT, PROFILE_OPTIONS


def records():
    runs = PROJECT / "runs"
    if not runs.is_dir():
        return []
    rows = []
    folders = (run for run in runs.iterdir() if run.name[0].isdigit() and run.is_dir())
    for run in sorted(folders, reverse=True)[:12]:
        for profile in PROFILE_OPTIONS:
            for file in sorted((run / profile).glob("*.json")):
                if not file.stem.startswith(("sakura-", "long-", "vision-")):
                    continue
                try:
                    result = json.loads(file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if result.get("decode_tps") is None:
                    predicted = (result.get("engine_timings") or {}).get("predicted_per_second")
                    result["decode_tps"] = round(predicted, 1) if predicted is not None else None
                rows.append({"run": run.name, "profile": profile, "scenario": file.stem,
                             "answer": f"/api/answer/{run.name}/{profile}/{file.stem}.txt",
                             "preview": (f"/api/preview/{run.name}/{profile}/{file.stem}.html"
                                         if file.with_suffix(".html").is_file() else None), **result})
    return rows
