"""Exercise run controls, two tabs, WebGL, project CSS and a public-site fixture."""
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch
from PIL import Image
from playwright.sync_api import expect, sync_playwright

from dialog_requests import Draft
from tests.browser_changes import answer
from tests.browser_smoke import response
from tests.browser_timeline import stream
from web import LabServer

HTML = """<!doctype html><link rel="stylesheet" href="./game.css">
<canvas id="world" width=400 height=300></canvas>
<canvas id="minimap" width="80" height="60"></canvas>
<button id="map" onclick="this.textContent='ok'">A</button>
<script type=module src="./game.js"></script>"""
CSS = """body{margin:0;background:#29456a}#world{width:100%;height:100%;position:fixed;inset:0}
#minimap{position:fixed;bottom:100px;right:40px;width:80px;height:60px}
#map{position:fixed;bottom:0;right:0;width:80px;height:60px;background:#ff2060;border:0;}"""
JS = """import {EffectComposer} from 'three/addons/postprocessing/EffectComposer.js';
import {UnrealBloomPass} from 'three/addons/postprocessing/UnrealBloomPass.js';
import {OutputPass} from 'three/addons/postprocessing/OutputPass.js';
const mapCtx = minimap.getContext('2d');
mapCtx.fillStyle = 'lime'; mapCtx.fillRect(0,0,80,60);
mapCtx.fillStyle = 'red'; mapCtx.fillRect(5,5,20,20);
const gl = world.getContext('webgl2');
gl.clearColor(0,0.5,1,1); gl.clear(gl.COLOR_BUFFER_BIT);
gl.enable(gl.SCISSOR_TEST);gl.scissor(0,0,40,40);
gl.clearColor(1,1,0,1);gl.clear(gl.COLOR_BUFFER_BIT);"""

def exercise(server, page, gates, requests):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(12000)
    item = page.locator
    folder = server.runs / "demo"
    folder.mkdir()
    (folder/"sub").mkdir()
    (folder/"sub"/"note.txt").write_text("test",encoding="utf8")
    (folder/"game.css").write_text(CSS)
    (folder/"game.js").write_text(JS)
    (folder/"game.html").write_text(HTML)
    (folder/".env").write_text("blocked")
    first = server.dialogs.begin(Draft(None,0,"Start",8192,False,(),folder=str(folder)))
    server.dialogs.finish(first,"Hello",{"finish":"stop"},"",False)
    key = first.dialog["id"]
    page.goto(f"http://127.0.0.1:{server.server_port}/?dialog={key}")
    item("#reasoning-level").select_option("improve3")
    item("#prompt").fill("Сделай тесты")
    item("#send").click()
    expect(item("#approval")).to_be_visible()
    item("#allow-full").click()
    expect(item("#access")).to_have_attribute("data-mode","full")
    expect(item(".work-activity").last).to_have_attribute("data-running","true")
    expect(item("[data-tool=write_file]")).to_have_count(2)
    assert (folder/"one.js").exists() and (folder/"two.js").exists()
    expect(item(".change-summary")).to_have_count(0)
    plan = item('#task-plan')
    before = plan.bounding_box()
    item("#plan-grip").press("ArrowDown")
    item("#plan-grip").press("ArrowLeft")
    assert plan.bounding_box()["width"] < before["width"] and plan.bounding_box()["height"] > before["height"]
    item("#prompt").fill("Нужна карта справа")
    item("#prompt").press("Enter")
    expect(item("#queued")).to_contain_text("карта")
    gates[0].set()
    expect(item("#queued")).to_be_hidden()
    expect(item('[data-tool=clarification]')).to_contain_text("карта")
    expect(item(".tool-shot")).to_have_count(3,timeout=16000)
    expect(item("#stop")).to_be_hidden()
    last = server.dialogs.get(key)["turns"][-1]
    metrics = last["metrics"]
    assert metrics["review_pass"] == 3 and metrics["access"]=="full"
    assert metrics["clarifications"] == ["Нужна карта справа"]
    assert any(m["content"]=="Нужна карта справа" for m in requests[4])
    expect(item(".change-row")).to_have_count(2)
    shots = [a for a in metrics["actions"] if a.get("shot")]
    def pixels(i):
        return Image.open(BytesIO(server.dialogs.shot(shots[i]["shot"]))).convert("RGB")
    img = pixels(0)
    print("Native",img.size,img.getpixel((5,5)),img.getpixel((img.width-5,img.height-5)),shots[0].get("warnings"))
    assert img.size == tuple(item("#preview-stage").evaluate("s=>[s.clientWidth,s.clientHeight]"))
    assert img.getpixel((5,5)) in ((0,128,255),(0,127,255))
    assert img.getpixel((img.width-5,img.height-5)) == (255,32,96)
    assert img.getpixel((img.width-110,img.height-150)) == (255,0,0)
    assert img.getpixel((img.width-55,img.height-120)) == (0,255,0)
    assert pixels(1).size == (80,60)
    assert pixels(1).tobytes() == img.crop((img.width-80,img.height-60,img.width,img.height)).tobytes()
    assert pixels(2).tobytes() == img.crop((5,5,150,90)).tobytes()
    assert not shots[0].get("warnings")
    frame = page.frame_locator("#preview-stage iframe")
    frame.locator("#map").click()
    item("#show-files").click()
    expect(item("#project-tree")).not_to_contain_text(".env")
    item("#project-tree summary").click()
    item("#project-tree button",has_text="note.txt").click()
    expect(item("#preview-source")).to_contain_text("test")
    item(".page-tab").first.locator("button").first.press("Alt+ArrowRight")
    expect(item(".page-tab").last).to_contain_text("game.html")
    item(".page-tab").last.locator("button").first.click()
    expect(frame.locator("#map")).to_have_text("ok")
    item("#preview-close").click()
    item("#show-pages").click()
    item("#project-tree button",has_text="game.html").click()
    expect(frame.locator("#map")).to_have_text("ok")
    page.screenshot(path="runs/panels-test.png",scale="css")
    item("#access").click()
    item('[value=ask]').check()
    item("#access-options .primary").click()
    item("#reasoning-level").select_option("off")
    item("#prompt").fill("Сайт")
    item("#send").click()
    expect(item("#approval-title")).to_contain_text("сайте")
    item("#allow").click()
    expect(item("#approval-details")).to_contain_text("Нажать",timeout=20000)
    item("#allow").click()
    expect(item("#stop")).to_be_hidden()
    expect(item(".site-image")).to_be_visible()
    assert "CLICKED" in str(requests[-1][-2]["content"])
    item(".page-tab").last.locator("button").last.click()
    assert not server.sites.tabs
    item("#prompt").fill("Ещё")
    item("#send").click()
    expect(item("#stop")).to_be_visible()
    item("#access").click()
    item('[value=full]').check()
    item("#access-options .primary").click()
    expect(item("#access")).to_have_attribute("data-mode","full")
    item("#prompt").fill("Заверши сейчас")
    item("#prompt").press("Enter")
    expect(item("#queued")).to_be_visible()
    gates[1].set()
    expect(item("#stop")).to_be_hidden()
    expect(item(".answer-content").last).to_have_text("Уточнение принято")
    assert requests[-1][-1]["content"] == "Заверши сейчас"
    page.reload()
    expect(item("[data-tool=clarification]")).to_have_count(2)
    assert not errors, errors
    print("Panels, permissions, mid-turn feedback, ×3, crop and website passed")

if __name__ == "__main__":
    gates = [Event(),Event()]
    script = [response("start_plan",steps=["Один","Два"]),
              response("write_file",path="one.js",content="1"),
              response("write_file",path="two.js",content="2"),
              nullcontext(stream("wait",gates[0],"start")),
              response("browser",action="open",path="game.html"),
              response("browser",action="crop",selector="#map"),
              response("browser",action="crop",x=5,y=5,to_x=150,to_y=90),
              response("complete_step",number=1,result="ok"),response("complete_step",number=2,result="ok"),
              *[answer("OK") for _ in range(4)],
              response("web_browser",action="open",url="https://example.com/"),
              response("web_browser",action="click",selector="button"),answer("Done"),
              nullcontext(stream("wait",gates[1])),answer("Уточнение принято")]
    requests = []
    def respond(*args,**kwargs):
        requests.append(list(args[2]["messages"]))
        return script.pop(0)
    site = b"""<button onclick="this.textContent='CLICKED'">Click</button>"""
    with TemporaryDirectory() as tmp, LabServer(port=0,runs=Path(tmp).resolve()) as server, \
            patch.object(server.jobs,"chat_port",return_value=1), \
            patch("web.request_json",return_value={"loaded":True,"images":True,"max_context":110592}), \
            patch("site_browser._get",return_value=("", "text/html",None,site)), \
            patch("chat_generation.response",side_effect=respond), sync_playwright() as driver:
        Thread(target=server.serve_forever,daemon=True).start()
        browser = driver.chromium.launch(channel="chrome",headless=True,chromium_sandbox=True)
        page = browser.new_page(viewport={"width":1440,"height":900},device_scale_factor=2)
        try:
            exercise(server,page,gates,requests)
        except Exception:
            print(page.locator("body").inner_text()[-1800:])
            raise
        finally:
            for gate in gates: gate.set()
            browser.close()
            server.shutdown()
