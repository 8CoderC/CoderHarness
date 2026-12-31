"""Exercise web approval, history, automation and off state with an isolated database."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from tests.browser_smoke import response
from tests.test_web_tools import HIT, DOC, image_file
from web import LabServer


def exercise(page, url, search, get):
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.goto(url)
    item = page.locator
    button = item("#web-search")
    expect(button).to_have_attribute("aria-pressed", "true")
    item("#prompt").fill("Найди рыбу")
    item("#send").click()
    for title in ("Отправить запрос", "Загрузить текст", "Загрузить изображение"):
        expect(item("#approval-title")).to_contain_text(title)
        item("#allow").click()
    expect(item("#send")).to_be_visible()
    assert get.call_count == 2
    page.reload()
    item(".reply-sources summary").click()
    expect(item(".reply-sources")).to_contain_text("Страница открыта")
    expect(item(".reply-sources")).to_contain_text("Изображений просмотрено 1")
    expect(item(".reply-sources a")).to_have_attribute("href", HIT["url"])
    expect(item("[data-tool=web_read]")).to_have_count(2)

    item("#access").click()
    item("#web-auto").check()
    item("#access-options .primary").click()
    page.reload()
    expect(item("#search-options")).to_contain_text("Без подтверждений")
    item("#search-query").fill("public")
    item("#prompt").fill("По моей фразе")
    item("#send").click()
    expect(item(".reply-sources summary").last).to_contain_text("public")
    expect(item("#send")).to_be_visible()
    assert search.call_count == 2
    expect(item("#search-query")).to_have_value("")
    button.click()
    page.reload()
    expect(button).to_have_attribute("aria-pressed", "false")
    expect(item("#search-options")).to_be_hidden()
    item("#clear").click()
    expect(button).to_be_enabled()
    expect(button).to_have_attribute("aria-pressed", "false")
    button.click()
    expect(item("#search-options")).to_contain_text("DuckDuckGo")
    for mode in ("read", "ask"):
        item("#access").click()
        item(f'input[value="{mode}"]').check()
        item("#access-options .primary").click()
        expect(button).to_have_attribute("aria-pressed", "true" if mode == "ask" else "false")
    for width in (390, 1024, 1360):
        page.set_viewport_size(dict(width=width, height=820))
        assert item("#composer").evaluate("e => e.scrollWidth <= e.clientWidth + 1"), width
    assert not errors, errors


if __name__ == "__main__":
    script = [response("web_search", query="fish"), response("web_read", source=1),
              response("web_read", source=1, find="Рыбы"), response("web_image", source=1, image=1),
              response(), response()]
    health = {"images": True, "loaded": True, "max_context": 110592}
    with TemporaryDirectory() as tmp, LabServer(port=0, runs=Path(tmp).resolve()) as server, \
            patch.object(server.jobs, "chat_port", return_value=1), patch("web.request_json", return_value=health), \
            patch("web_search.search_web", return_value=[HIT]) as search, \
            patch("web_search.fetch", side_effect=[DOC, ("", "", "", image_file())]) as get, \
            patch("chat_generation.response", side_effect=script), sync_playwright() as driver:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = driver.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        try:
            exercise(browser.new_page(), f"http://127.0.0.1:{server.server_port}/", search, get)
            print("Web tools UI passed")
        finally:
            browser.close()
            server.shutdown()
