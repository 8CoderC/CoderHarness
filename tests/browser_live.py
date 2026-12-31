"""Exercise native canvas motion, preview and screenshots with a scripted model."""
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from dialog_requests import Draft
from tests.browser_smoke import response
from web import LabServer


HTML = """<!doctype html><style>body{margin:0}canvas{display:block}</style>
<canvas width=800 height=600></canvas>
<script>
const canvas=document.querySelector('canvas'), ctx=canvas.getContext('2d');
let dx=0;
document.onpointermove=e=>{if(e.buttons)dx=e.clientX};
function render(t){
 ctx.fillStyle=dx?'orange':'blue';ctx.fillRect(0,0,800,600);
 ctx.fillStyle='white';ctx.fillRect((t/7)%600,100,80,80);
 ctx.beginPath();ctx.moveTo(50,50);ctx.lineTo(750,50);ctx.lineTo(750,550);ctx.lineTo(50,550);
 ctx.closePath();ctx.stroke();
 ctx.beginPath();ctx.arc(400,530,20,0,Math.PI*2);ctx.fill();
 requestAnimationFrame(render);
}
requestAnimationFrame(render)
</script>"""
def final_answer(release):
    if not release.wait(30):
        raise TimeoutError("Waiting for live controls")
    yield b'data: {"choices":[{"delta":{"content":"OK"}}]}'
    yield b'data: {"choices":[{"finish_reason":"stop"}],"usage":{"prompt_tokens":100,"completion_tokens":1}}'
    yield b'data: [DONE]'


def resize(page, selector, delta, y):
    panel = page.locator(selector)
    box = panel.bounding_box()
    x = box["x"]
    page.mouse.move(x, y)
    assert panel.locator(".panel-resize").evaluate("""e => e.matches(':hover') &&
      getComputedStyle(e).cursor==='col-resize' && getComputedStyle(e,'::after').content==='none'""")
    page.mouse.down()
    page.mouse.move(x + delta, y, steps=8)
    page.mouse.up()
    width = panel.bounding_box()["width"]
    assert abs(width - box["width"] + delta) < 2, (selector, width, box)
    return width


def exercise(server, page, release):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    store = server.dialogs
    first = store.begin(Draft(None, 0, "Проверка трансляции", 8192, False, ()))
    store.finish(first, f"~~~html\n{HTML}\n~~~", {"finish": "stop"}, "", True)
    chat = first.dialog["id"]
    page.goto(f"http://127.0.0.1:{server.server_port}/?dialog={chat}")
    item = page.locator
    item("#prompt").fill("Покрути сцену")
    item("#send").click()
    item("#allow").click()
    expect(item("#preview-stage iframe")).to_be_visible(timeout=12000)
    expect(item(".tool-shot")).to_have_count(3, timeout=20000)
    expect(item("#watch")).to_have_count(0)
    frame = page.frame_locator("#preview-stage iframe")
    assert frame.locator("canvas").evaluate("() => dx") == 545
    width = item("#preview-stage iframe").evaluate("e=>e.clientWidth")
    height = item("#preview-stage iframe").evaluate("e=>e.clientHeight")
    assert item(".tool-shot img").first.evaluate("e=>e.naturalWidth") == width
    item(".open-clip").click()
    page.wait_for_function("document.querySelector('#shot-viewer video')?.currentTime > .1")
    page.keyboard.press("Escape")
    item(".tool-shot").last.click()
    page.wait_for_function("document.querySelector('#shot-viewer img').naturalWidth === 180")
    page.keyboard.press("Escape")
    saved = resize(page, "#html-preview", 95, 740)
    release.set()
    expect(item("#send")).to_be_visible()
    assert not server.views
    metrics = store.get(chat)["turns"][-1]["metrics"]
    assert "live_frame" not in str(metrics)
    opening = metrics["actions"][0]
    assert opening["width"] == width and opening["height"] == height
    assert "наблюдение" in opening["motion"]
    assert "залипание" in opening["risks"]
    data = store.clip(opening["clip"])
    assert len(data) > 256
    Path("runs/improve-motion.webm").write_bytes(data)
    item("#preview-code").click()
    item("#preview-view").click()
    assert frame.locator("canvas").evaluate("() => dx") == 545
    item("#prompt").fill("Обычное сообщение")
    item("#send").click()
    expect(item(".answer-content").last).to_have_text("Новая версия")
    assert frame.locator("canvas").evaluate("() => dx") == 545
    item("#preview-close").click()
    item(".open-preview").click()
    assert abs(item("#html-preview").bounding_box()["width"] - saved) < 2
    item("#preview-close").click()
    item("#toggle-chat-panels").click()
    page.wait_for_timeout(250)
    resize(page, "#chat-panels", -80, 320)
    page.reload()
    expect(item(".tool-shot")).to_have_count(3)
    expect(item(".open-clip")).to_be_visible()
    assert not errors, errors
    print("Native preview and motion checks passed")
if __name__ == "__main__":
    release = Event()
    script = [response("browser", action="open"),
              response("browser", action="drag", x=250, y=200, to_x=545, to_y=420),
              response("browser", action="crop", x=100, y=50, to_x=280, to_y=260),
              nullcontext(final_answer(release)), response()]
    health = {"images": True, "loaded": True, "max_context": 110592}
    with TemporaryDirectory() as tmp, LabServer(port=0, runs=Path(tmp).resolve()) as server, \
            patch.object(server.jobs, "chat_port", return_value=1), patch("web.request_json", return_value=health), \
            patch("chat_generation.response", side_effect=script), sync_playwright() as driver:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = driver.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        try:
            exercise(server, browser.new_page(viewport={"width": 1440, "height": 850}), release)
        finally:
            release.set()
            browser.close()
            server.shutdown()
