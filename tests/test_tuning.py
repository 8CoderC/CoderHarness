"""Check 100K settings and start-up diagnostics without launching the model."""

import unittest
from unittest.mock import Mock, patch

import basalt_isolated
import runtime
import telemetry
import web


class TuningTests(unittest.TestCase):
    @patch("runtime.BASALT", new=runtime.PROJECT / "tests" / "fixture")
    def test_full_prompt_and_reply(self):
        config = runtime.profile("auto-100k", 8091)
        model = config["models"][0]
        self.assertGreaterEqual(model["max-context"], 100_000 + 8192)
        self.assertEqual((model["kv"], model["max-running"], model["vision"]), ("int8", 1, "dynamic"))
        self.assertTrue(model["fit-max-tokens"])
        engine = config["engine"]
        self.assertEqual(engine["expert-cache"], "auto")
        self.assertGreaterEqual(engine["vram-reserve-mib"], 2048)
        self.assertGreaterEqual(engine["ram-reserve-mib"], 3072)
        self.assertGreater(engine["prompt-cache"], 0)
        self.assertEqual(set(runtime.PROFILE_OPTIONS), {"auto-100k", "text-100k"})
        with self.assertRaises(KeyError):
            runtime.profile("baseline", 8091)
        text = runtime.profile("text-100k", 8091)
        self.assertEqual(text["models"][0]["vision"], "off")
        self.assertEqual(text["engine"]["resident-budget-gib"], 10)
        self.assertEqual(text["engine"]["ram-reserve-mib"], 4096)
        self.assertEqual(text["engine"]["vram-reserve-mib"], 2432)
        self.assertEqual(text["models"][0]["max-context"], model["max-context"])

    def test_profile_paths(self):
        for name in runtime.PROFILE_OPTIONS:
            suffix = f"20261212-000000-000000/{name}/sakura-1"
            self.assertIsNotNone(web.ANSWER_PATH.fullmatch(f"/api/answer/{suffix}.txt"))
            self.assertIsNotNone(web.PREVIEW_PATH.fullmatch(f"/api/preview/{suffix}.html"))

    @patch("basalt_isolated.ctypes.windll")
    @patch("basalt_isolated.subprocess.run")
    def test_missing_cuda(self, run, windll):
        windll.kernel32.GetErrorMode.return_value = 2
        run.return_value = Mock(returncode=-1073741515, stderr=b"")
        with self.assertRaisesRegex(RuntimeError, "cublas64_13"):
            basalt_isolated.check_engine("basalt.exe")
        windll.kernel32.SetErrorMode.assert_called_once_with(0x8003)
        run.assert_called_once()

    @patch("telemetry.subprocess.check_output", return_value="13576, 2419\n")
    def test_driver_free_instead_of_total_minus_used(self, _read):
        monitor = telemetry.MemoryMonitor()
        monitor.samples = [telemetry.memory_sample()]
        self.assertEqual(monitor.metrics()["vram_min_free_mib"], 2419)
        self.assertEqual(monitor.metrics()["vram_peak_mib"], 13576)
