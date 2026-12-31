"""Release only the Basalt processes started by this Coder Harness instance."""

import json
import subprocess
from time import perf_counter

import psutil

from telemetry import MIB, memory_sample


def _stop_tree(process):
    try:
        root = psutil.Process(process.pid)
        children = root.children(recursive=True)
    except psutil.NoSuchProcess:
        children = []
    known = []
    for child in children:
        try:
            known.append({"pid": child.pid, "name": child.name(), "working_set_mib": round(child.memory_info().rss / MIB)})
        except psutil.NoSuchProcess:
            continue

    if process.stdin is not None:
        process.stdin.close()
    forced = False
    try:
        process.wait(timeout=12)
    except subprocess.TimeoutExpired:
        forced = True
        process.terminate()
        process.wait(timeout=8)

    _, alive = psutil.wait_procs(children, timeout=3)
    if alive:
        forced = True
        for child in reversed(alive):
            try:
                child.terminate()
            except psutil.NoSuchProcess:
                continue
        _, alive = psutil.wait_procs(alive, timeout=5)
    return {"children_before": known, "remaining_pids": [child.pid for child in alive],
            "exit_code": process.returncode, "forced": forced}


def close_engine(process, workspace, before_load):
    starting = perf_counter()
    before_stop = memory_sample()
    stop = _stop_tree(process)
    result = {**stop, "seconds": round(perf_counter() - starting, 2), "before_load": before_load,
              "before_stop": before_stop, "after_stop": memory_sample()}
    (workspace / "shutdown-memory.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    if stop["remaining_pids"]:
        raise RuntimeError(f"После выгрузки остались дочерние процессы: {stop['remaining_pids']}")
    return result
