"""Check dismissing a plan and folding long replies with an isolated chat database.
Run from qwen-lab using python -B -m tests.browser_folding.
"""
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from dialog_requests import Draft
from tests.browser_smoke import response
from web import LabServer


def streamed_code(resume):
    yield b'data: {"choices":[{"delta":{"content":"~~~python\\nprint(1)\\n"}}]}'
    if not resume.wait(15):
        raise TimeoutError("Waiting for code fold")
    yield b'data: {"choices":[{"delta":{"content":"print(2)\\n~~~"}}]}'
    yield b'data: {"choices":[{"finish_reason":"stop"}],"usage":{"prompt_tokens":100,"completion_tokens":12}}'
    yield b'data: [DONE]'


def exercise(server, page, resume):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    store = server.dialogs
    first = store.begin(Draft(None, 0, "Покажи пример с длинным кодом", 500, False, ()))
    source = "\n".join(f"print({i})" for i in range(1500))
    answer = f"Пример программы\n\n~~~python\n{source}\n~~~\n\nВторой пример\n\n~~~html\n<p>Итог</p>\n~~~\n\nКонец ответа"
    steps = [{"title": "Написать код", "result": "Готово"}, {"title": "Проверить", "result": "Готово"}]
    store.finish(first, answer, {"finish": "stop", "plan": steps}, "", False)
    page.goto(f"http://127.0.0.1:{server.server_port}/?dialog={first.dialog['id']}")
    item = page.locator
    plan = item("#task-plan")
    expect(plan).to_be_visible()
    item("#task-plan summary").click()
    expect(item("#plan-steps")).to_be_visible()
    item("#plan-close").click()
    expect(plan).to_be_hidden()
    page.reload()
    expect(item(".code-frame")).to_have_count(2)
    expect(plan).to_be_hidden()
    item(".work-activity summary").click()
    expect(item(".work-log")).to_contain_text("Написать код")
    item(".work-activity summary").click()

    block = item(".code-frame").first
    expect(block.locator(".code-stats")).to_contain_text("1 500 строк")
    expect(block.locator(".hljs-number").first).to_be_visible()
    fold = block.locator(".code-fold")
    item("#messages").evaluate("m => m.scrollTop = 16000")
    expect(fold).to_be_in_viewport()
    fold.click()
    expect(block.locator("pre")).to_be_hidden()
    expect(fold).to_be_in_viewport()
    expect(item(".code-frame").last.locator("pre")).to_be_visible()
    assert block.locator("code").text_content().rstrip() == source
    expect(block.locator(".copy-button")).to_be_enabled()
    expect(item(".open-preview")).to_be_enabled()
    fold.click()
    expect(block.locator("pre")).to_be_visible()
    expect(fold).to_be_in_viewport()
    item("#messages").evaluate("m => m.scrollTop = m.scrollHeight")
    page.set_viewport_size({"width": 360, "height": 800})
    expect(item(".code-fold").last).to_be_in_viewport()
    item(".code-fold").last.click()
    item(".open-preview").click()
    expect(item("#html-preview")).to_be_visible()
    item("#preview-close").click()
    page.set_viewport_size({"width": 1360, "height": 850})
    item("#prompt").fill("Дай следующий пример")
    item("#send").click()
    expect(item("#approval")).to_be_visible()
    expect(plan).to_be_visible()
    item("#deny").click()
    expect(item("#plan-count")).to_have_text("2 / 2")
    live = item(".message-assistant").last.locator(".code-frame")
    live.locator(".code-fold").click()
    expect(live.locator("pre")).to_be_hidden()
    expect(live.locator(".code-stats")).to_have_text("1 строка · 9 символов · 9 Б")
    resume.set()
    expect(item("#send")).to_be_visible()
    expect(live.locator("pre")).to_be_hidden()
    expect(live.locator("code")).to_contain_text("print(2)")
    expect(live.locator(".code-stats")).to_have_text("2 строки · 18 символов · 18 Б")
    page.screenshot(path="runs/plan-and-code.png")
    item("#plan-close").click()
    page.reload()
    expect(item(".message-assistant")).to_have_count(2)
    expect(plan).to_be_hidden()
    assert not errors, errors


if __name__ == "__main__":
    resume = Event()
    script = [response("start_plan", steps=["Первый", "Второй"]),
              response("browser", action="open", html="<p>Пример</p>"),
              response("complete_step", number=1, result="Готово"),
              response("complete_step", number=2, result="Готово"), nullcontext(streamed_code(resume))]
    health = {"images": True, "loaded": True, "max_context": 110592}
    with TemporaryDirectory() as tmp, LabServer(port=0, runs=Path(tmp).resolve()) as server, \
            patch.object(server.jobs, "chat_port", return_value=1), patch("web.request_json", return_value=health), \
            patch("chat_generation.response", side_effect=script), sync_playwright() as driver:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = driver.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        try:
            exercise(server, browser.new_page(viewport={"width": 1360, "height": 850}), resume)
            print("Folding checks passed")
        finally:
            resume.set()
            browser.close()
            server.shutdown()
