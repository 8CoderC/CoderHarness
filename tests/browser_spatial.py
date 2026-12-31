"""Exercise spatial diagnostics through the actual embedded capture bridge."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
import sys

from playwright.sync_api import expect, sync_playwright

from dialog_requests import Draft
from tests.browser_smoke import response
from web import LabServer


SCENE = """<!doctype html>
<style>body {margin:0} button{overflow:hidden; white-space:nowrap; width:35px}</style>
<button>Long clipped caption</button>
<script type=module>
import * as T from 'https://unpkg.com/three@0.160.0/build/three.module.js';
const scene = new T.Scene();
function box(name, w,h,d,y) {
  const item = new T.Mesh(new T.BoxGeometry(w,h,d), new T.MeshBasicMaterial());
  item.position.y = y;
  item.name = name;
  scene.add(item);
  return item;
}
box('base',10,.5,10,-.25);
box('layer',9,.2,9,.7);
const wall = box('wall',1,4,4,2.5);
wall.rotation.y = .35;
const mover = box('mover',.3,.3,.3,3);
function tick(t) {
  mover.position.x = .1*Math.tanh(t/10000);
  scene.updateMatrixWorld();
  requestAnimationFrame(tick);
}
tick(0);
</script>"""


def exercise(server, page, source):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    first = server.dialogs.begin(Draft(None, 0, "Проверка", 8192, False, ()))
    server.dialogs.finish(first, f"~~~html\n{source}\n~~~", {"finish": "stop"}, "", True)
    page.goto(f"http://127.0.0.1:{server.server_port}/?dialog={first.dialog['id']}")
    item = page.locator
    item("#prompt").fill("Проверь страницу")
    item("#send").click()
    item("#allow").click()
    expect(item("#send")).to_be_visible(timeout=30000)
    expect(item(".tool-shot")).to_have_count(1)
    action = server.dialogs.get(first.dialog["id"])["turns"][-1]["metrics"]["actions"][0]
    assert not action.get('warnings'), action.get('warnings')
    print(action.get("risks"), action.get("diagnostics"))
    if source == SCENE:
        assert all(s in action['risks'] for s in ('mover', 'wall', 'зазор', 'layer', 'base', 'обрезан'))
        expect(item(".tool-warning summary")).to_contain_text("Риск пересечения")
    elif source.startswith('<!doctype html>') and 'safe-case' in source:
        assert not action.get("risks")
    else:
        assert 'Group' in action.get("diagnostics", '')
    assert not errors, errors


if __name__ == '__main__':
    sources = [Path(sys.argv[1]).read_text(encoding="utf-8-sig")] if len(sys.argv) > 1 else [
        SCENE, SCENE.replace('Long clipped caption', 'OK').replace('9,.2,9,.7','9,.2,9,.1')
        .replace('wall.rotation.y', 'wall.position.x = 4; /*safe-case*/ wall.rotation.y')]
    script = [reply for _ in sources for reply in (response("browser", action="open"), response())]
    snapshots = []
    def respond(*args, **kwargs):
        snapshots.append(list(args[2]["messages"]))
        return script.pop(0)
    with TemporaryDirectory() as tmp, LabServer(port=0, runs=Path(tmp).resolve()) as server, \
            patch.object(server.jobs, "chat_port", return_value=1), \
            patch("web.request_json", return_value={"images": True, "loaded": True, "max_context": 110592}), \
            patch("chat_generation.response", side_effect=respond), sync_playwright() as driver:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = driver.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        try:
            for source in sources:
                page = browser.new_page(viewport={"width": 1440, "height": 850})
                exercise(server, page, source)
                if source == SCENE:
                    messages = snapshots[-1]
                    assert 'Риск пересечения' in messages[-2]['content']
                page.close()
            print("Spatial checks passed")
        finally:
            browser.close()
            server.shutdown()
