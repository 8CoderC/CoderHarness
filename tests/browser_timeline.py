"""Stream round boundaries through the real UI, with a private temporary database."""
from contextlib import nullcontext
import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from dialog_requests import Draft
from web import LabServer


def stream(thought, release=None, update=None):
    def chunk(**delta):
        return b"data: " + json.dumps({"choices": [{"delta": delta}]}).encode()
    yield chunk(reasoning_content=thought)
    if release and not release.wait(25):
        raise TimeoutError("Waiting for timeline")
    if update:
        yield chunk(content=update)
        yield chunk(tool_calls=[{"index": 0, "id": "tool", "function": {"name": "list_files", "arguments": "{}"}}])
        yield b'data: {"choices":[{"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":50,"completion_tokens":10}}'
    else:
        yield chunk(content="OK")
        yield b'data: {"choices":[{"finish_reason":"stop"}],"usage":{"prompt_tokens":80,"completion_tokens":10}}'
    yield b'data: [DONE]'


def exercise(server, page, release):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    first = server.dialogs.begin(Draft(None, 0, "Начало", 8192, False, (), folder=str(server.runs)))
    server.dialogs.finish(first, "Пример\n\n" * 70, {"finish": "stop"}, "", False)
    page.goto(f"http://127.0.0.1:{server.server_port}/?dialog={first.dialog['id']}")
    item = page.locator
    item('#prompt').fill('Посмотри файл')
    data = page.evaluate("""() => {
      const c = document.createElement('canvas');
      c.width = 700; c.height = 240;
      c.getContext('2d').fillRect(0,0,700,240);
      return c.toDataURL().split(',')[1];
    }""")
    item('#file').set_input_files(dict(name="Изображение из буфера.png", mimeType="image/png",
                                       buffer=base64.b64decode(data)))
    item('#send').click()
    thoughts = item('.message-assistant').last.locator('.work-activity')
    expect(item('.tool-entry')).to_have_count(1)
    expect(thoughts).to_have_count(1)
    expect(thoughts.last).to_be_in_viewport()
    expect(thoughts.last).to_have_attribute("data-running", "true")
    thoughts.last.locator('summary').click()
    expect(thoughts.last.locator('pre')).to_have_text('До\n\n🔍\n\nПосле вызова')
    img = item('.sent-image img')
    expect(img).to_be_visible()
    img.click()
    page.wait_for_function("document.querySelector('#shot-viewer img').naturalWidth === 700")
    assert item('#shot-viewer').bounding_box()['width'] == page.viewport_size['width']
    item('#shot-viewer img').click()
    assert item('#shot-viewer img').bounding_box()['width'] == 700
    with page.expect_download() as saved:
        item('#shot-viewer a').click()
    assert saved.value.path().read_bytes() == base64.b64decode(data)
    page.keyboard.press('Escape')
    messages = item('#messages')
    messages.evaluate("m => m.scrollTop = 250")
    expect(item('#jump-to-latest')).to_be_visible()
    release.set()
    expect(item('#send')).to_be_visible()
    expect(thoughts).to_have_count(1)
    expect(thoughts.locator('pre')).to_be_visible()
    assert abs(messages.evaluate("m => m.scrollTop") - 250) < 2
    item('#jump-to-latest').click()
    expect(thoughts.last).to_be_in_viewport()
    for reload in [False, True]:
        if reload:
            page.reload()
        expect(thoughts).to_have_count(1)
        expect(thoughts.locator('pre')).to_have_text('До\n\n🔍\n\nПосле вызова\n\nИтог')
        order = item('.thought,.tool-update,.tool-entry').evaluate_all(
            "els=>els.map(e=>e.classList[1]||e.classList[0])")
        assert order == ['tool-update','tool-entry']*2, order
        page.wait_for_function("document.querySelector('.sent-image img')?.naturalWidth === 700")
    assert not errors, errors


if __name__ == "__main__":
    release = Event()
    script = [nullcontext(stream("До\n\n🔍", update="Читаю.")),
              nullcontext(stream("После вызова", release, "Сверяю.")), nullcontext(stream("Итог"))]
    with TemporaryDirectory() as tmp, LabServer(port=0, runs=Path(tmp).resolve()) as server, \
            patch.object(server.jobs, "chat_port", return_value=1), \
            patch("web.request_json", return_value={"loaded": True, "images": True, "max_context": 110592}), \
            patch("chat_generation.response", side_effect=script), sync_playwright() as driver:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = driver.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        try:
            exercise(server, browser.new_page(viewport={"width": 1280, "height": 850}), release)
            print("Timeline, scroll and image checks passed")
        finally:
            release.set()
            browser.close()
            server.shutdown()
