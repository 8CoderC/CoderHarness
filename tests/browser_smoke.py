"""Exercise the real UI, approval route and offline Chrome tools with a scripted model.
Run from qwen-lab using python -B -m tests.browser_smoke.
"""
from contextlib import nullcontext
from pathlib import Path
import json
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from playwright.sync_api import sync_playwright, expect
from web import LabServer
from dialog_requests import Draft


def response(name=None, **args):
    delta = {"content": "Новая версия"} if not name else {"tool_calls": [
        {"id": "step", "index": 0, "function": {"name": name, "arguments": json.dumps(args)}}]}
    events = [{"choices": [{"delta": delta}]}, {"choices": [{"finish_reason": "tool_calls" if name else "stop"}],
              "usage": {"prompt_tokens": 120, "completion_tokens": 12}}]
    return nullcontext([b"data: " + json.dumps(e).encode() for e in events] + [b"data: [DONE]"])


def exercise(server, page):
    page.set_default_timeout(12000)
    errors = []
    page.add_init_script("""window.SpeechRecognition = class {
      start() { window.recognizer = this; }
      stop() { this.onend(); }
      abort() { this.onend(); }
    }""")
    page.on("pageerror", lambda e: errors.append(str(e)))
    store = server.dialogs
    first = store.begin(Draft(None, 0, "Проверить счётчик", 500, False, (), folder=str(server.runs)))
    store.finish(first, "Исходный ответ", {"finish": "stop"}, "", False)
    chat = first.dialog["id"]
    url = f"http://127.0.0.1:{server.server_port}/?dialog={chat}"
    page.goto(url)
    item = page.locator
    item('#prompt').fill('Проверь')
    item('#dictate').click()
    page.evaluate("recognizer.onresult({results:[[{transcript:'страницу'}]]})")
    expect(item('#prompt')).to_have_value('Проверь страницу')
    item('#dictate').click()
    expect(item('#dictate')).to_have_attribute('aria-pressed','false')
    item('#prompt').fill('')
    item("#access").click()
    expect(item('input[value="ask"]')).to_be_checked()
    item("#access-cancel").click()
    item(".improve").click()
    expect(item("#approval")).to_be_visible()
    expect(item(".answer-content").first).to_have_text("Исходный ответ")
    item("#deny").click()
    expect(item("#approval-path")).to_contain_text("ok.txt")
    item("#allow").click()
    expect(item("#approval-title")).to_contain_text("страницу")
    item("#allow").click()
    expect(page.frame_locator('#preview-stage iframe').locator('button')).to_have_text("Готово", timeout=20000)
    expect(item(".reply-archive")).to_contain_text("Исходный ответ")
    expect(item(".answer-content").last).to_have_text("Новая версия")
    assert not (server.runs / "no.txt").exists()
    assert (server.runs / "ok.txt").read_text() == "approved"
    expect(item(".tool-shot")).to_have_count(2)
    expect(item(".tool-entry")).to_have_count(4)
    assert item(".tool-shot img").first.evaluate("e => e.naturalWidth") == item("#preview-stage iframe").evaluate("e => e.clientWidth")
    page.screenshot(path="runs/tool-controls-desktop.png")
    page.set_viewport_size({"width": 390, "height": 844})
    page.screenshot(path="runs/tool-controls-mobile.png")
    item("#preview-close").click()
    item("#access").click()
    item('input[value="read"]').check()
    item("#access-options .primary").click()
    expect(item("#web-search")).to_be_disabled()
    page.reload()
    expect(item("#access")).to_have_attribute("data-mode", "read")
    expect(item(".reply-archive")).to_contain_text("Исходный ответ")
    expect(item(".answer-content").last).to_have_text("Новая версия")
    assert not errors, errors


if __name__ == "__main__":
    html = """<!doctype html><meta charset="utf-8"><style>body{display:grid;place-items:center;height:100vh;
    margin:0;background:#f5f5f7}button{font:24px system-ui;padding:18px 32px;color:white;background:#314465;
    border:none;border-radius:12px}</style><button onclick="this.textContent='Готово'">Добавить</button>"""
    script = [response("write_file", path="no.txt", content="denied"),
              response("write_file", path="ok.txt", content="approved"),
              response("browser", action="open", html=html),
              response("browser", action="click", selector="button"), response()]
    health = {"images": True, "loaded": True, "max_context": 110592}
    with TemporaryDirectory() as tmp, LabServer(port=0, runs=Path(tmp).resolve()) as server, \
            patch.object(server.jobs, "chat_port", return_value=1), patch("web.request_json", return_value=health), \
            patch("chat_generation.response", side_effect=script), sync_playwright() as driver:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = driver.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        try:
            exercise(server, browser.new_page(viewport={"width": 1440, "height": 880}))
            print("Browser checks passed")
        finally:
            browser.close()
            server.shutdown()
