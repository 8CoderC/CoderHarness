"""Check cleanup ordering without trimming the host's RAM or raising UAC."""

from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import jobs
import mem_reduct
import runtime


class MemReductLifecycleTest(unittest.TestCase):
    def run_session(self, cleaner, enabled=True):
        model_ready = Event()
        trace = []

        def clean():
            trace.append("clean")
            return cleaner(len(trace))

        def start(*_args, **_options):
            trace.append("spawn")
            model_ready.set()
            return object()

        def stop(*_args):
            trace.append("engine-exited")
            return {"remaining_pids": []}

        with TemporaryDirectory() as directory, patch.multiple(
            jobs, PROJECT=Path(directory), is_listening=lambda _port: False,
        ), patch.multiple(
            runtime, BASALT=Path(__file__).resolve().parent / "fixture",
            engine_lock=nullcontext, is_listening=lambda _port: False,
            wait_for_engine=lambda *_args: None, close_engine=stop,
            memory_sample=lambda: {"ram_available_mib": 11000},
        ), patch.object(runtime.subprocess, "Popen", side_effect=start), patch.object(mem_reduct, "clean", side_effect=clean):
            app = jobs.LabJobs(workspace=Path(directory) / "chat-engine")
            app.start("chat", ["auto-100k"], clean_system=enabled)
            if model_ready.wait(0.5):
                app.stop_chat()
            app.thread.join(timeout=3)
            self.assertFalse(app.thread.is_alive())
        return trace, app.state()

    def test_clean_before_spawn_and_after_engine_exit(self):
        trace, state = self.run_session(lambda _: {"before": {}, "after": {}})
        self.assertEqual(trace, ["clean", "spawn", "engine-exited", "clean"])
        self.assertEqual(state["system_cleanup"]["before"]["status"], "finished")
        self.assertEqual(state["system_cleanup"]["after"]["status"], "finished")

    def test_declined_elevation_never_spawns_the_model(self):
        def decline(_):
            raise RuntimeError("Запрос прав отменён.")

        trace, state = self.run_session(decline)
        self.assertEqual(trace, ["clean"])
        self.assertEqual(state["system_cleanup"]["before"]["status"], "error")

    def test_cancelled_post_cleanup_preserves_model_shutdown_result(self):
        def decline_after(count):
            if count == 4:
                raise RuntimeError("Запрос прав отменён.")
            return {}

        trace, state = self.run_session(decline_after)
        self.assertEqual(trace, ["clean", "spawn", "engine-exited", "clean"])
        self.assertEqual(state["cleanup"]["remaining_pids"], [])
        self.assertEqual(state["system_cleanup"]["after"]["status"], "error")

    def test_unchecked_option_skips_system_cleanup(self):
        trace, state = self.run_session(lambda _: {}, enabled=False)
        self.assertEqual(trace, ["spawn", "engine-exited"])
        self.assertEqual(state["system_cleanup"], {})
