"""No browser, real chat, or external network needed."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from access import Approvals, RunControl
from site_browser import PublicPage, validate


class Controls(TestCase):
    def test_pending_approval_is_scoped_to_stream(self):
        approvals = Approvals()
        draft = SimpleNamespace(access="ask", web_auto=True)
        other = RunControl(approvals, None, draft)

        def emit(event):
            key = event["approval"]["token"]
            self.assertEqual(other.change({"mode": "full"}), {})
            self.assertFalse(approvals.pending[key]["ready"].is_set())
            self.assertEqual(control.change({"mode": "full"}), {"resolved": key})

        control = RunControl(approvals, emit, draft)
        self.assertTrue(control.allow("web_browser", dict(url="https://example.com/", details="click")))
        self.assertTrue(control.allow("write_file", {}))
        control.change({"mode":"read"})
        self.assertFalse(control.allow("write_file", {}))
        self.assertFalse(control.allow("web_browser", {}))

    def test_clarifications_before_final_commit(self):
        control = RunControl(Approvals(), None, SimpleNamespace(access="ask", web_auto=False))
        for text in ("Проверить", "Затем закончить"):
            control.change({"message":text})
        self.assertEqual(control.receive(finishing=True), ["Проверить", "Затем закончить"])
        self.assertFalse(control.closed)
        self.assertEqual(control.receive(finishing=True), [])
        with self.assertRaises(ValueError):
            control.change({"message":"Опоздало"})

    @patch("site_browser._get")
    def test_browser_rejects_cross_origin_and_non_get(self, fetch):
        page = PublicPage()
        page.origin = ("example.com",443)
        page.deadline = float("inf")
        page.requests = page.blocked = 0
        page.remaining = 200
        for method, url in (("GET","https://example.net"),("POST","https://example.com/"),
                            ("GET","http://127.0.0.1:8092/api/status"),("GET","file:///C:/test")):
            route = Mock()
            route.request = SimpleNamespace(url=url,method=method,resource_type="document")
            page.route(route)
            route.abort.assert_called_once()
        fetch.assert_not_called()
        with self.assertRaises(ValueError):
            validate({"action":"open","url":"file:///C:/test"})
        with self.assertRaises(ValueError):
            validate({"action":"fill"})
