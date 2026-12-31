"""Check partial tool arguments, three review passes and persisted diffs in a disposable chat."""
from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from dialog_requests import Draft
from tests.browser_changes import answer
from tests.browser_smoke import response
from web import LabServer


def writing(release):
    def chunk(name=None, **fields):
        if name:
            fields.update(name=name)
        delta = {"tool_calls": [{"index": 0, "id": "code", "function": fields}]}
        return b"data: " + json.dumps({"choices": [{"delta": delta}]}).encode()
    yield b'data: ' + json.dumps({"choices":[{"delta":{"content":"Добавлю кнопку и проверю, как меняется счётчик."}}]}).encode()
    data = json.dumps({"path": "index.html", "content":
        '<!doctype html>\n<html lang="ru">\n<body>\n<button>Счётчик</button>\n<script>\n'
        'let count = 0;\ndocument.querySelector("button").onclick = event => {\n'
        '  event.target.textContent = ++count;\n};\n</script>\n</body>\n</html>'})
    end = data.index('</script>')
    yield chunk('write_file', arguments=data[:5])
    for i in range(5, end, 3):
        yield chunk(arguments=data[i:min(end, i+3)])
    if not release.wait(20):
        raise TimeoutError("No code shown")
    yield chunk(arguments=data[end:])
    yield b'data: {"choices":[{"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":50,"completion_tokens":10}}'
    yield b'data: [DONE]'


def exercise(server, page, release):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    root = server.runs / 'demo'
    root.mkdir()
    first = server.dialogs.begin(Draft(None, 0, "Задача", 8192, False, (), folder=str(root)))
    server.dialogs.finish(first, "Готов к работе.", {"finish": "stop"}, "", False)
    page.goto(f"http://127.0.0.1:{server.server_port}/?dialog={first.dialog['id']}")
    item = page.locator
    item('#access').click()
    item('input[value="full"]').check()
    item('#access-options .primary').click()
    item('#reasoning-level').select_option("improve3")
    item('#prompt').fill('Сделай счётчик в HTML.')
    item('#send').click()
    code = item('.tool-code pre').first
    expect(code).to_be_visible()
    expect(code).to_contain_text('Счётчик')
    expect(code).to_contain_text('++count')
    assert not (root/'index.html').exists()
    assert not code.locator('script').count()
    page.screenshot(path='runs/improve-stream.png', animations='disabled')
    release.set()
    expect(item('#send')).to_be_visible(timeout=20000)
    for reload in (False, True):
        if reload:
            page.reload()
        expect(item('#reasoning-level')).to_have_value("improve3")
        expect(item('[data-tool=stage]')).to_contain_text(["Улучшение 1 из 3","Улучшение 2 из 3","Улучшение 3 из 3"])
        expect(item('.answer-content').last).to_have_text("Проверил счётчик.")
        item('.tool-code summary').first.click()
        expect(code).to_contain_text('++count')
        if not reload:
            expect(item('#preview-device')).to_have_count(0)
            item('#messages').evaluate('e => e.scrollTop = e.scrollHeight')
            page.screenshot(path='runs/improve-review.png')
    assert not errors, errors


if __name__ == '__main__':
    release = Event()
    script = [nullcontext(writing(release)), response('browser', action='open', path='index.html'),
              answer("Написал код."), answer("Сравнил с заданием."),
              response('browser', action='click',selector='button'), answer("Кнопка работает."),
              answer("Проверил счётчик.")]
    with TemporaryDirectory() as tmp, LabServer(port=0, runs=Path(tmp).resolve()) as server, \
            patch.object(server.jobs, "chat_port", return_value=1), \
            patch("web.request_json", return_value={"loaded": True, "images": True, "max_context": 110592}), \
            patch("chat_generation.response", side_effect=script), sync_playwright() as driver:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = driver.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        try:
            exercise(server, browser.new_page(viewport={"width": 1360, "height": 850}), release)
            print("Live code and improvement checks passed")
        finally:
            release.set()
            browser.close()
            server.shutdown()
