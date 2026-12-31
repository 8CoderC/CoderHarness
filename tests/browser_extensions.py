"""Exercise the real settings UI, MCP prompt and scrolling with temporary dialogs."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect

from tests.browser_smoke import response
from tests.test_extensions import ARGS, LOCAL
from dialog_requests import Draft
from web import LabServer


def scroll_checks(page, server):
    first = server.dialogs.begin(Draft(None, 0, "Длинный ответ", 4096, False, ()))
    server.dialogs.finish(first, "Текст абзаца\n\n" * 350, {"finish": "stop"}, "", False, "Мысль\n" * 450)
    page.goto(f"http://127.0.0.1:{server.server_port}/?dialog={first.dialog['id']}")
    item = page.locator
    messages = item('#messages')
    jump = item('#jump-to-latest')
    expect(item('.answer-content')).to_be_visible()
    messages.evaluate("m => m.scrollTop = 200")
    expect(jump).to_be_visible()
    # Append output while the original scroll animation would still be in progress.
    jump.click()
    page.evaluate("""async () => {
      const answer = document.querySelector('.answer-content');
      for (let i = 0; i < 18; i++) {
        await new Promise(requestAnimationFrame);
        answer.appendChild(document.createElement('p')).textContent = 'Ещё одна строка';
      }
    }""")
    gap = "m => m.scrollHeight - m.clientHeight - m.scrollTop"
    expect(jump).to_be_hidden(timeout=2200)
    assert abs(messages.evaluate(gap)) < 2
    messages.evaluate("m => m.scrollTop -= 700")
    expect(jump).to_be_visible()
    jump.hover()
    page.mouse.wheel(0, 1200)
    expect(jump).to_be_hidden(timeout=2500)
    assert abs(messages.evaluate(gap)) < 2
    item('.work-activity summary').click()
    messages.evaluate("m => m.scrollTop = 500")
    expect(jump).to_be_visible()
    messages.hover()
    page.mouse.wheel(0, 920)
    page.wait_for_function("document.getElementById('messages').scrollTop > 1000")
    item('.work-activity summary').click()
    jump.click()
    expect(jump).to_be_hidden()
    assert abs(messages.evaluate(gap)) < 2
    page.set_viewport_size(dict(width=1280, height=750))
    messages.evaluate("m => m.scrollTop -= 100")
    expect(jump).to_be_visible()
    page.set_viewport_size(dict(width=1280, height=850))
    expect(jump).to_be_hidden()
    messages.evaluate("m => m.scrollTop = 300")
    expect(jump).to_be_visible()
    page.evaluate("document.querySelector('.answer-content').append(document.createElement('p'))")
    assert abs(messages.evaluate("m=>m.scrollTop") - 300) < 2
    print("Scroll checks passed")


def settings_checks(page, server):
    url = f"http://127.0.0.1:{server.server_port}/"
    page.goto(url)
    item = page.locator
    expect(page).to_have_title("Coder Harness")
    item("#open-extensions").click()
    expect(item("#skills-list select")).to_have_count(5)
    for width in (360, 768, 1280):
        page.set_viewport_size(dict(width=width, height=850))
        assert item("#extensions").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
        if width != 768:
            item("#extensions").screenshot(path=f"runs/harness-skills-{width}.png", animations="disabled")
    item("#skill-debugging").select_option("on")
    expect(item("#ext-status")).to_contain_text("Сохранено")
    item("#mcp-tab").click()
    item("#add-mcp").click()
    item("#mcp-name").fill("demo")
    item("#mcp-url").fill("http://example.org/mcp")
    item("#connect-mcp").click()
    expect(item("#ext-status")).to_contain_text("HTTPS")
    item("#mcp-type").select_option("stdio")
    item("#mcp-command").fill(LOCAL["command"])
    item("#mcp-args").fill("\n".join(LOCAL["args"]))
    item("#connect-mcp").click()
    expect(item("#ext-status")).to_contain_text("Подключено")
    item("#mcp-list summary").click()
    expect(item("#mcp-list code")).to_contain_text("echo")
    item("#extensions").screenshot(path="runs/harness-mcp.png")
    item("#close-extensions").click()
    page.reload()
    item("#open-extensions").click()
    expect(item("#skill-debugging")).to_have_value("on")
    item("#close-extensions").click()
    item("#access").click()
    item('input[value="full"]').check()
    item("#access-options .primary").click()
    item("#prompt").fill("Вызови demo через MCP $code-quality")
    item("#send").click()
    expect(item("#approval-title")).to_contain_text("MCP")
    expect(item("#approval-path")).to_contain_text("demo / echo")
    expect(item("#approval-details")).to_contain_text("белка")
    expect(item("#allow-full")).to_be_hidden()
    item("#allow").click()
    expect(item("#send")).to_be_visible()
    expect(item('[data-tool=mcp_call]')).to_contain_text("симв.")
    page.reload()
    expect(item(".reply-skills")).to_contain_text("debugging")
    expect(item(".reply-skills")).to_contain_text("code-quality")
    expect(item('[data-tool=mcp_call]')).to_contain_text("demo / echo")
    item("#prompt").fill("Теперь откажись")
    item("#send").click()
    expect(item("#approval-title")).to_contain_text("MCP")
    item("#deny").click()
    expect(item('[data-tool=mcp_call]').last).to_contain_text("отклонено")
    expect(item("#send")).to_be_visible()
    item("#open-extensions").click()
    item("#mcp-tab").click()
    item("#mcp-list button:text-is('Отключить')").click()
    expect(item("#mcp-list")).to_contain_text("Отключён")
    item("button:text-is('Удалить')").click()
    item("button:text-is('Да, удалить')").click()
    expect(item("#mcp-list")).to_contain_text("Пока нет")
    item("#close-extensions").click()
    print("Settings and MCP UI passed")


if __name__ == "__main__":
    script = [response("mcp_list", server="demo"), response("mcp_call", **ARGS), response(),
              response("mcp_call", **ARGS), response()]
    with TemporaryDirectory() as tmp, LabServer(port=0, runs=Path(tmp).resolve()) as server, \
            patch.object(server.jobs, "chat_port", return_value=1), \
            patch("web.request_json", return_value={"loaded":True, "max_context":110592}), \
            patch("chat_generation.response", side_effect=script), sync_playwright() as driver:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = driver.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        try:
            page = browser.new_page(viewport={"width":1280, "height":850})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(7000)
            settings_checks(page, server)
            scroll_checks(page, server)
            assert not errors, errors
        finally:
            browser.close()
            server.shutdown()
