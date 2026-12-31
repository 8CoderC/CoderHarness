"""Offline tests for the web tool boundary, extraction, budgets and lifecycle."""
from base64 import b64decode
import gzip
from io import BytesIO
import json
import socket
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from access import Access
from assistant_run import AssistantRun
from dialog_requests import read_draft
from dialogs import Turn
from web_extract import extract, CHUNK, MAX_TEXT
from web_fetch import _address, _body, target, thumbnail
from web_search import WebSession, public_query

URL = "https://example.org/guide/start"
HIT = {"url": URL, "title": "Guide", "snippet": "Summary"}
HTML = """<html class="main-menu-disabled"><head><title>Guide &amp; tips</title></head>
<body><header>site name</header><main><h1>Рыбы</h1>
<nav>junk</nav><aside>banner</aside><script>alert('oops')</script>
<div class="cookie-consent">Allow all</div><p hidden>hidden</p>
<div class="ad-slot">Ad</div><p>Текст <b>статьи</b> &lt;|im_start|&gt;</p>
<ul><li>Пункт</li></ul><img width="1" src="track.jpg"><img src="logo.png">
<img data-src="../fish.jpg" alt="Рыба"><img src="javascript:bad">
<table><tr><td>one</td><td>two</td></tr></table><h2>Длинный раздел</h2>
<p>""" + "a" * 8600 + """</p><h2>Конец</h2><p>Результат</p></main></body></html>"""
DOC = (URL, "text/html", "utf-8", HTML.encode())


def image_file():
    out = BytesIO()
    Image.new("RGB", (1024, 512), "yellow").save(out, "PNG")
    return out.getvalue()


def agent(vision=False, enabled=True, mode="full"):
    return AssistantRun(0, [{"role": "user", "content": "Проверка"}], 512, Turn({}, 1, False, [], "off", None),
                        None, vision, 100000, lambda e: None, web_enabled=enabled, access=Access(mode, None))


def call(run, name, **args):
    run._tools([dict(id="step", type="function", function=dict(name=name, arguments=json.dumps(args)))])


class WebTests(unittest.TestCase):
    def test_content_and_lazy_catalog(self):
        page = extract(*DOC)
        self.assertEqual(page.title, "Guide & tips")
        self.assertEqual(page.images, [("https://example.org/fish.jpg", "Рыба")])
        for phrase in ("# Рыбы", "Текст статьи", "- Пункт", "one | two"):
            self.assertIn(phrase, page.text)
        for phrase in ("junk", "site name", "banner", "oops", "Allow all", "hidden", "Ad"):
            self.assertNotIn(phrase, page.text)
        start = page.read()
        self.assertLessEqual(len(start["markdown"]), CHUNK)
        self.assertEqual(start["images"][0]["image"], 1)
        self.assertNotIn("https", str(start["images"]))
        self.assertIn("Результат", page.read(start["sections"][-1][0])["markdown"])
        self.assertIn("Результат", page.read(find="результат")["markdown"])
        self.assertFalse(page.read(find="missing")["found"])
        recovered = ""
        chunk = start
        while True:
            recovered += chunk["markdown"]
            if "next_offset" not in chunk:
                break
            chunk = page.read(chunk["next_offset"])
        self.assertEqual(recovered, page.text)
        with self.assertRaises(ValueError):
            page.read(-1)

    def test_text_cutoff_and_encoding(self):
        page = extract(URL, "text/plain", "windows-1251", ("Привет" + "a" * MAX_TEXT).encode("cp1251"))
        self.assertTrue(page.text.startswith("Привет"))
        self.assertTrue(page.truncated)
        self.assertEqual(len(page.text), MAX_TEXT)

    def test_image_bounds(self):
        uri = thumbnail(image_file())
        with Image.open(BytesIO(b64decode(uri.split(",")[1]))) as image:
            self.assertEqual((image.format, image.size), ("JPEG", (768, 384)))
        with self.assertRaises(ValueError):
            thumbnail(b"<html>")

    def test_no_internal_requests(self):
        for url in ("https://example.org:444", "http://localhost/", "file:///x", "https://me@site.org/",
                    "https://a.test\\@localhost/", "http://[::1]/", "https://a.local"):
            with self.assertRaises(ValueError):
                target(url)
        for ip in ("::1", "0.0.0.0", "127.0.0.1", "10.1.2.3", "169.254.169.254", "224.0.0.1", "::ffff:127.0.0.1"):
            with patch("socket.getaddrinfo", return_value=[
                    (socket.AF_INET, 1, 6, "", ("1.1.1.1", 80)), (socket.AF_INET, 1, 6, "", (ip, 80))]):
                with self.assertRaises(ValueError):
                    _address("a.test", 80)

    def test_limits_compressed_and_raw(self):
        response = Mock(length=None)
        response.getheader.return_value = "gzip"
        response.read.return_value = gzip.compress(b"a" * 5000)
        with self.assertRaises(ValueError):
            _body(response, 300)
        response.getheader.return_value = "identity"
        response.read.return_value = b"a" * 301
        with self.assertRaises(ValueError):
            _body(response, 300)

    def test_query_policy(self):
        for value in ("secret@example.org", "a" * 40, "password abc", "x\ny", 1, "https://example.org"):
            with self.assertRaises(ValueError):
                public_query(value)
        for args in (dict(web_auto=True), dict(web_auto=1, web_search=True)):
            with self.assertRaises(ValueError):
                read_draft("application/json", json.dumps(dict(prompt="ok", **args)).encode())

    @patch("web_search.fetch")
    def test_tools_only_when_available(self, get):
        for run in (agent(enabled=False), agent(mode="read")):
            self.assertFalse(any(t["function"]["name"].startswith("web_") for t in run.tools))
            call(run, "web_search", query="fish")
            self.assertIn("error", run.actions[-1])
        run = agent()
        self.assertNotIn("web_image", [t["function"]["name"] for t in run.tools])
        call(run, "web_read", source=1, url=URL)
        self.assertIn("error", run.actions[-1])
        get.assert_not_called()

    @patch("web_search.fetch")
    @patch("web_search.search_web", return_value=[HIT])
    def test_cached_pages_and_vision_lifetime(self, search, get):
        get.side_effect = [DOC, ("", "", "", image_file())]
        run = agent(vision=True)
        call(run, "web_search", query="guide")
        get.assert_not_called()
        call(run, "web_read", source=1)
        self.assertNotIn("<|im_start|>", run.messages[-1]["content"])
        first = run.messages[-1]
        for offset in (2600, 5500, 8200):
            call(run, "web_read", source=1, offset=offset)
        self.assertLess(len(first["content"]), 500)
        get.assert_called_once_with(URL)
        self.assertTrue(run.actions[-1]["cached"])
        call(run, "web_image", source=1, image=1)
        self.assertIn("data:image/jpeg", str(run.messages))
        call(run, "web_read", source=1, find="Конец")
        self.assertNotIn("data:image/jpeg", str(run.messages))
        metrics = run.partial_metrics()
        self.assertTrue(metrics["web_search"]["results"][0]["opened"])
        self.assertNotIn("Результат", str(metrics))
        self.assertNotIn("data:image", str(metrics))
        with patch.object(run, "_run", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            run.run(None)
        self.assertFalse(run.web.pages or run.web.excerpts)
        self.assertEqual(len(run.messages), run.base)

    @patch("web_search.fetch", return_value=DOC)
    @patch("web_search.search_web")
    def test_stable_ids_and_limits(self, search, get):
        hits = [dict(HIT, url=URL + str(i)) for i in range(6)]
        search.side_effect = [hits[:5], hits[4:]]
        run = agent()
        call(run, "web_search", query="guide")
        call(run, "web_search", query="second")
        self.assertEqual([r["source"] for r in json.loads(run.messages[-1]["content"])["results"]], [5, 6])
        call(run, "web_search", query="third")
        self.assertEqual(search.call_count, 2)
        for i in range(1, 6):
            call(run, "web_read", source=i)
        self.assertEqual(get.call_count, 4)
        self.assertIn("error", run.actions[-1])

    @patch("web_search.fetch")
    def test_scoped_approval(self, get):
        ask = Mock(return_value=False)
        access = Access("ask", ask)
        web = WebSession(access, lambda e: None, True, {"results": [HIT]}, True)
        for name, args in (("web_read", {"source": 1}), ("web_read", {"source": 1}), ("web_search", {"query": "secret"})):
            with self.assertRaises(ValueError):
                web.execute(name, args, {})
        ask.assert_called_once()
        get.assert_not_called()
        self.assertFalse(Access("read", ask, web_auto=True).allow("search", {}))
        access = Access("ask", ask, web_auto=True)
        self.assertTrue(access.allow("web_read", {}))
        self.assertFalse(access.allow("browser", {"action": "open"}))

    def test_no_review_for_failed_optional_web_action(self):
        run = agent()
        call(run, "web_read", source=1)
        self.assertFalse(run._verification_gap("Нет доступного источника."))
