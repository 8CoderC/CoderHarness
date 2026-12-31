"""Isolated UI checks for file changes and language metadata."""
from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from playwright.sync_api import expect, sync_playwright
from tests.browser_smoke import response
from tests.browser_live import resize
from dialog_requests import Draft
from web import LabServer


def answer(text):
    events = [{"choices": [{"delta": {"content": text}}]},
              {"choices": [{"finish_reason": "stop"}], "usage": {"prompt_tokens": 100, "completion_tokens": 84}}]
    return nullcontext([b"data: " + json.dumps(event).encode() for event in events] + [b"data: [DONE]"])


def exercise(server, page):
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    repo = server.runs / "demo"
    repo.mkdir()
    (repo / "main.py").write_bytes(b'def welcome(name):\n    return "Hi " + name\n')
    store = server.dialogs
    turn = store.begin(Draft(None, 0, "Примеры кода", 500, False, (), folder=str(repo)))
    store.finish(turn, '~~~cs\nusing System;\nConsole.WriteLine("C#");\n~~~\n\n~~~\nfn main() { println!("Rust"); }\n~~~\n\n~~~\nprint("Привет")\n~~~',
                 {"finish": "stop"}, "", False)
    page.goto(f"http://127.0.0.1:{server.server_port}/?dialog={turn.dialog['id']}")
    item = page.locator
    expect(item(".code-language")).to_have_text(["C#", "Rust", "Python"])
    expect(item(".code-frame").first.locator(".hljs-keyword").first).to_be_visible()
    item("#access").click()
    item('input[value="full"]').check()
    item("#access-options .primary").click()
    item("#prompt").fill("Обнови приветствие и добавь страницу")
    item("#send").click()
    expect(item(".change-file")).to_have_count(2)
    expect(item("#send")).to_be_visible()
    expect(item(".tool-shot")).to_have_count(1)
    item("#preview-close").click()
    expect(item(".code-language").last).to_have_text("HTML")
    expect(item(".code-stats").last).to_have_text("1 строка · 16 символов · 25 Б")
    expect(item(".change-summary .change-heading")).to_contain_text("Изменено 2 файла")
    expect(item(".change-summary .change-heading .insertions")).to_have_text("+4")
    expect(item(".change-summary .change-heading .deletions")).to_have_text("−1")
    page.reload()
    expect(item(".change-file")).to_have_count(2)
    item(".change-file").first.hover()
    expect(item("#change-peek")).to_contain_text("Hi ")
    item(".open-file").last.click()
    expect(item("#preview-filename")).to_have_text("views/index.html")
    expect(item("#preview-stage iframe")).to_be_visible()
    item("#preview-close").click()
    item(".open-file").first.click()
    expect(item("#preview-source")).to_contain_text("Добрый день")
    item("#preview-close").click()
    page.screenshot(path="runs/change-preview.png")
    item(".change-summary .change-heading").click()
    expect(item("#changes-panel")).to_be_visible()
    expect(item('.diff-line[data-op="+"]')).to_have_count(4)
    expect(item('.diff-line[data-op="-"]')).to_have_count(1)
    expect(item("#changes-files")).to_contain_text("Добрый день")
    page.screenshot(path="runs/change-panel.png")
    resize(page, "#changes-panel", 145, 400)
    resize(page, "#changes-panel", -75, 35)
    item("#changes-wrap").click()
    page.keyboard.press("Escape")
    expect(item("#changes-panel")).to_be_hidden()
    page.set_viewport_size({"width": 360, "height": 820})
    assert item(".code-toolbar").last.evaluate("e => e.scrollWidth <= e.clientWidth")
    item(".change-file").last.click()
    expect(item("#changes-panel-resize")).to_be_hidden()
    expect(item(".diff-file[open] .change-name")).to_have_text("index.html")
    expect(item(".diff-file[open] .diff-line")).to_have_count(3)
    item("#changes-close").click()
    expect(item("#changes-panel")).to_be_hidden()
    page.screenshot(path="runs/change-mobile.png")
    item("#prompt").fill("Сделай большой файл")
    item("#send").click()
    expect(item(".change-file")).to_have_count(3)
    item(".change-file").last.click()
    expect(item(".diff-line")).to_have_count(500)
    item(".diff-more").click()
    expect(item(".diff-line")).to_have_count(601)
    expect(item(".diff-line").last.locator(".diff-number").last).to_have_text("601")
    expect(item(".diff-more")).to_have_count(0)
    assert not errors, errors


if __name__ == "__main__":
    script = [response("read_file", path="main.py"),
              response("edit_file", path="main.py", old="Hi ", new="Привет, "),
              response("edit_file", path="main.py", old="Привет, ", new="Добрый день, "),
              response("write_file", path="views/index.html", content="<main>\n  <h1>Привет!</h1>\n</main>\n"),
              answer("Сохранил файл."),
              response("browser", action="open", path="views/index.html"),
              answer("Обновил приветствие и добавил страницу.\n\n~~~html\n<p>Привет 👋</p>\n~~~"),
              response("write_file", path="large.txt", content="a\n"*600 + "b"*300 + "\n"),
              answer("Записал большой файл.")]
    health = {"images": True, "loaded": True, "max_context": 110592}
    with TemporaryDirectory() as tmp, LabServer(port=0, runs=Path(tmp).resolve()) as server, \
            patch.object(server.jobs, "chat_port", return_value=1), patch("web.request_json", return_value=health), \
            patch("chat_generation.response", side_effect=script), sync_playwright() as driver:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = driver.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        try:
            exercise(server, browser.new_page(viewport={"width": 1440, "height": 900}))
            print("Change viewer checks passed")
        finally:
            browser.close()
            server.shutdown()
