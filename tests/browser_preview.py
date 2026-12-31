"""Check a long thought, plan, preview and camera controls in a temporary chat."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from dialog_requests import Draft
from page_tools import PageTools
from web import LabServer


HTML = """<!doctype html><html><head>
<script type="importmap">{"imports":{"three":"https://unpkg.com/three@0.160.0/build/three.module.js",
"three/addons/":"https://cdn.jsdelivr.net/npm/three@0.160.0/examples/jsm/"}}</script>
<style>body{margin:0;background:#254261;color:white;font:24px system-ui;padding:2rem}</style>
</head><body><button onclick="this.textContent='Пауза'">Старт</button>
<p id="info"></p>
<script type="module">
import {REVISION} from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
info.textContent = REVISION + ' ' + OrbitControls.name;
let down=false;
document.onpointerdown=()=>down=true;
document.onpointermove=e=>{if(down) info.textContent='drag '+e.clientX};
document.onwheel=e=>info.textContent='wheel '+e.deltaY;
</script></body></html>"""


def offline():
    events = []
    tool = PageTools(None, events.append)
    try:
        result, _ = tool.action("open", html=HTML)
        assert "160 OrbitControls" in result and not tool.errors, result
        result, _ = tool.action("drag", x=60, y=160, to_x=400, to_y=290)
        assert "drag 400" in result and len(events) == 3, result
        assert events[1]["frame"]["before"] and events[2]["frame"]["gesture"]
        result, _ = tool.action("scroll", delta=-150)
        assert "wheel -150" in result, result
        boxes = """<script type="module">
        import {Scene,BoxGeometry,InstancedMesh,Matrix4,MeshBasicMaterial} from
        'https://unpkg.com/three@0.160.0/build/three.module.js';
        const s=window.scene=new Scene(), b=new InstancedMesh(new BoxGeometry(),new MeshBasicMaterial(),2);
        b.setMatrixAt(1,new Matrix4().makeTranslation(1,0,0)); s.add(b);
        </script>"""
        result, _ = tool.action("open", html=boxes)
        assert not tool.geometry and not tool.errors, result
        tool.page.evaluate("window.scene.children[0].instanceMatrix.array[28]=0.5")
        result, _ = tool.action("screenshot")
        assert "Z-fighting" in result, result
        result, _ = tool.action("open", html='<script src="https://unpkg.com/other.js"></script>')
        assert "other.js" in result and tool.errors, result
    finally:
        tool.close()


def exercise(server, page):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    store = server.dialogs
    t = store.begin(Draft(None, 0, "Пример страницы", 8192, False, ()))
    store.finish(t, f"~~~html\n{HTML}\n~~~", {"finish": "stop"}, "", True)
    chat = t.dialog["id"]
    t = store.begin(Draft(chat, 1, "Покрути сцену и проверь на телефоне", 8192, False, ()))
    steps = [{"title": "Открыть предыдущий HTML в браузере", "result": "Готово"},
             {"title": "Проверить поворот камеры по горизонтали и вертикали с нескольких ракурсов"},
             {"title": "Проверить масштаб колёсиком мыши и на узком экране"}]
    action = dict(name="browser", operation="drag", x=100, y=90, to_x=350, to_y=220,
                  screenshot=True, width=1100, height=740)
    store.finish(t, "Выполнил перетаскивание.", dict(finish="stop", plan=steps, actions=[action],
                 reasoning_tokens=2200, elapsed_ms=45000), "", False, "Проверяю разные ракурсы.\n" * 3000)
    page.goto(f"http://127.0.0.1:{server.server_port}/?dialog={chat}")
    item = page.locator
    item("#task-plan summary").click()
    item(".open-preview").click()
    panel = item("#html-preview")
    frame = page.frame_locator("#preview-stage iframe")
    expect(frame.locator("#info")).to_have_text("160 OrbitControls")
    expect(item("#preview-error")).to_be_hidden()
    frame.locator("button").click()
    item("#preview-code").click()
    assert item("#preview-source code").text_content().rstrip() == HTML
    expect(item("#preview-source .hljs-tag").first).to_be_visible()
    item("#preview-view").click()
    expect(frame.locator("button")).to_have_text("Пауза")
    expect(item("#preview-device")).to_have_count(0)
    assert frame.locator("body").evaluate("()=>[innerWidth,innerHeight]") == item("#preview-stage").evaluate(
        "e => [e.clientWidth,e.clientHeight]")
    expect(frame.locator("button")).to_have_text("Пауза")
    handle = item("#preview-resize")
    original = panel.bounding_box()["width"]
    x = panel.bounding_box()["x"]
    page.mouse.move(x, 350)
    page.mouse.down()
    page.mouse.move(x + 180, 350, steps=12)
    page.mouse.up()
    assert abs(panel.bounding_box()["width"] - (original - 180)) < 2
    handle.press("ArrowLeft")
    saved = panel.bounding_box()["width"]
    assert abs(saved - (original - 156)) < 2
    item("#preview-expand").click()
    expect(handle).to_be_hidden()
    item("#preview-expand").click()
    summary = item(".work-activity summary").last
    expect(summary).to_contain_text("снимков 1")
    summary.click()
    expect(item(".work-log").last).to_contain_text("(100, 90) → (350, 220)")
    item("#messages").evaluate("m => m.scrollTop = m.scrollHeight - 1400")
    expect(summary).to_be_in_viewport()
    assert abs(summary.bounding_box()["y"] - item("#messages").bounding_box()["y"]) < 2
    page.screenshot(path="runs/preview-desktop.png")
    summary.locator(".work-fold").click()
    expect(item(".work-reasoning").last).to_be_hidden()
    expect(summary).to_be_in_viewport()
    page.reload()
    item(".open-preview").click()
    assert abs(panel.bounding_box()["width"] - saved) < 2
    handle.dblclick()
    assert abs(panel.bounding_box()["width"] - original) < 2
    page.set_viewport_size({"width": 360, "height": 800})
    expect(handle).to_be_hidden()
    item("#preview-code").click()
    expect(item("#preview-source code")).to_be_visible()
    assert item("#preview-close").bounding_box()["x"] < 330
    page.screenshot(path="runs/preview-mobile.png")
    item("#preview-close").click()
    assert not errors, errors


if __name__ == "__main__":
    offline()
    with TemporaryDirectory() as tmp, LabServer(port=0, runs=Path(tmp).resolve()) as server, \
            patch.object(server.jobs, "chat_port", return_value=1), \
            patch("web.request_json", return_value={"loaded": True, "max_context": 110592}), sync_playwright() as driver:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = driver.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 850})
            page.route("https://**/*", lambda route: route.abort())
            exercise(server, page)
            print("Preview checks passed")
        finally:
            browser.close()
            server.shutdown()
