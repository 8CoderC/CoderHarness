"""Exercise both transports without any external network, external accounts or model."""
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from access import Access, Approvals, RunControl
from assistant_run import AssistantRun
from dialog_requests import Draft
from dialogs import Turn
from harness import mcp, skills
from harness.settings import Settings, parse_spec
from tests.mcp_fixture import Peer
from work_folder import Folder

LOCAL = dict(type="stdio", command=sys.executable,
             args=["-B", str(Path(__file__).with_name("mcp_fixture.py").resolve())])
ARGS = dict(server="demo", tool="echo", arguments={"text": "белка"})


class TestExtensions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.settings = Settings(self.root)

    def test_studio_png_only(self):
        import base64, io
        from PIL import Image
        def result(width):
            buf=io.BytesIO()
            Image.new('RGB', (width, 3)).save(buf, 'PNG')
            return {'content':[{'type':'image','mimeType':'image/png','data':base64.b64encode(buf.getvalue()).decode()}]}
        image, size = mcp.studio_image(result(960))
        self.assertTrue(image.startswith("data:image/png;base64,"))
        self.assertEqual(size, (960,3))
        self.assertIsNone(mcp.studio_image(result(2000)))
        self.assertIsNone(mcp.studio_image({'content':[{'type':'image','mimeType':'image/png','data':'invalid'}]}))

    def test_auto(self):
        self.assertEqual(skills.select("Сколько будет 2 + 3?", {}), [])
        self.assertEqual(set(skills.select("Сверстай лендинг на HTML", {})), {"ui-design", "code-quality"})
        self.assertEqual(len(skills.select("Исправь ошибку в игре, дизайн CSS HTML", {})), 2)
        self.assertEqual(skills.select("$ui-design", {}), ["ui-design"])
        self.assertEqual(skills.select("$ui-design", {"ui-design":"off"}), [])
        self.assertEqual(skills.select("3D аквариум", {}), ["creative-coding"])
        self.assertEqual(skills.select("привет", {"project-planner":"on"}), ["project-planner"])

    def test_persist_and_protect(self):
        self.settings.handle(dict(op="skill", id="debugging", mode="on"))
        restored = Settings(self.root)
        self.assertEqual(restored.modes, {"debugging":"on"})
        with self.assertRaises(ValueError):
            Folder(self.root).read(".harness/settings.json")
        with self.assertRaises(ValueError):
            Folder(self.root / ".harness")

    def test_validation(self):
        for url in ("file:///path", "http://example.org/", "https://bad@demo.org/mcp",
                    "https://example.org/mcp?token=secret", "https://example.org/#secret"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                parse_spec(dict(type="http", url=url))
        with self.assertRaises(ValueError):
            parse_spec(dict(type="stdio", command="node", env=["KEY=value"]))

    def test_broken_config_leaves_chat_usable(self):
        self.settings.file.parent.mkdir()
        self.settings.file.write_text('{"modes":{},"servers":{"bad":null}}', encoding="utf-8")
        restored = Settings(self.root)
        self.assertFalse(restored.enabled())
        with self.assertRaises(ValueError):
            restored.handle(dict(op="view"))

    def test_timeout_closes_child(self):
        slow = dict(LOCAL, args=["-c", "import time; time.sleep(30)"])
        with patch("harness.mcp.TIMEOUT", 0.25), self.assertRaisesRegex(ValueError, "Истекло"):
            mcp.discover(parse_spec(slow))

    def test_failed_refresh_keeps_previous_catalog(self):
        self.settings.handle(dict(op="connect", id="demo", spec=LOCAL))
        with self.assertRaises(ValueError):
            self.settings.handle(dict(op="connect", id="demo", replace=True,
                                      spec=dict(LOCAL, command="missing-fixture-program.exe")))
        self.assertIn("echo", self.settings.enabled()["demo"]["tools"])

    def test_stdio(self):
        self.settings.handle(dict(op="connect", id="demo", spec=LOCAL))
        tools = mcp.Tools(Settings(self.root))
        self.addCleanup(tools.close)
        access = Access("ask", lambda _: True)
        self.assertIn("inputSchema", tools.execute("mcp_list", ARGS, access, {}))
        self.assertIn("белка", tools.execute("mcp_call", ARGS, access, {}))
        data = tools.execute("mcp_call", dict(ARGS, tool="length"), access, {})
        self.assertIn("length", data)
        self.assertIn("5", data)

    def test_http_and_approval(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Peer) as peer, patch.dict(os.environ, DEMO_MCP="local-test"):
            peer.events = []
            Thread(target=peer.serve_forever, daemon=True).start()
            try:
                spec = dict(type="http", url=f"http://127.0.0.1:{peer.server_port}/mcp", token_env="DEMO_MCP")
                view = self.settings.handle(dict(op="connect", id="demo", spec=spec))
                self.assertNotIn("local-test", self.settings.file.read_text(encoding="utf-8"))
                self.assertEqual(view["servers"][0]["tools"], ["echo", "length"])
                self.assertEqual(peer.events, ["initialize","notifications/initialized","tools/list","tools/list","delete"])
                peer.events.clear()
                tools = mcp.Tools(self.settings)
                requests = []
                access = Access("full", lambda details: requests.append(details) or True)
                tools.execute("mcp_list", {"server":"demo"}, access, {})
                self.assertFalse(peer.events)
                try:
                    tools.execute("mcp_call", ARGS, access, {})
                    tools.execute("mcp_call", ARGS, access, {})
                finally:
                    tools.close()
                self.assertEqual(len(requests), 2)
                self.assertEqual(peer.events, ["initialize","notifications/initialized","tools/call","tools/call","delete"])
            finally:
                peer.shutdown()

    def test_read_denied_and_revoke(self):
        self.settings.handle(dict(op="connect", id="demo", spec=LOCAL))
        tools = mcp.Tools(self.settings)
        with patch("harness.mcp.connect") as connect:
            for mode in ("read", "full", "auto"):
                with self.assertRaises(ValueError):
                    tools.execute("mcp_call", ARGS, Access(mode, lambda _: False), {})
            tools = mcp.Tools(self.settings)
            def revoke(_):
                self.settings.handle(dict(op="toggle", id="demo", enabled=False))
                return True
            with self.assertRaises(ValueError):
                tools.execute("mcp_call", ARGS, Access("ask", revoke), {})
            connect.assert_not_called()
        self.assertFalse(mcp.Tools(self.settings).servers)
        self.settings.handle(dict(op="remove", id="demo"))
        self.assertFalse(Settings(self.root).servers)

    def test_live_control_never_auto_confirms(self):
        control = RunControl(Approvals(), lambda _: None, Draft(None, 0, "x", 512, False, (), access="full"))
        self.assertIsNone(control.automatic("mcp_call"))
        self.assertTrue(control.automatic("write_file"))

    def test_agent_skips_continuation(self):
        for continuation in (False, True):
            agent = AssistantRun(1, [{"role":"user", "content":"Пример"}], 512,
                                 Turn({}, 1, continuation, [], "off", None), None, False, 10000,
                                 lambda _: None, prompt="Составь план", extensions=self.settings)
            self.assertEqual(agent.skills, [] if continuation else ["project-planner"])
            self.assertEqual("Навык project-planner" in agent.messages[0]["content"], not continuation)
            self.assertNotIn("mcp_list", str(agent.tools))
