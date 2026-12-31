from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from playwright.sync_api import sync_playwright, expect
from web import LabServer
from dialog_requests import Draft
from urllib.parse import urlparse

def check(server, page):
    page.set_default_timeout(4500)
    errors=[]
    page.on('pageerror',lambda e: errors.append(str(e)))
    base=f'http://127.0.0.1:{server.server_port}'
    store=server.dialogs
    def chat(name):
        turn=store.begin(Draft(None,0,name,64,False,()))
        store.finish(turn,"сообщение "+name,{"finish":"stop"},"",False)
        return turn.dialog["id"]
    a=chat("Мой первый чат")
    b=chat("Японский сад и аквариум, длинный заголовок")
    c=chat("Урок")
    link=base+'/api/dialogs/'+a+'/delete'
    rev=store.get(a)['revision']
    assert page.request.post(link,data={'revision':rev}).status==403
    for ver,status in [(True,400),(rev-1,409)]:
        assert page.request.post(link,headers={'Origin':base},data={'revision':ver}).status==status
    page.goto(base+'/?dialog='+a)
    el=page.locator
    expect(el('#chat-title')).to_have_text('Мой первый чат')
    el('#prompt').fill('Черновик первого чата')
    def row(title):return el('#dialog-list li').filter(has_text=title)
    def remove(title):
        line=row(title)
        line.hover()
        line.locator('.delete-dialog').click()
        expect(el('#delete-chat')).to_be_visible()
        expect(el('#delete-chat-name')).to_contain_text(title)
    remove('Японский')
    expect(el('#delete-chat button[value=cancel]')).to_be_focused()
    page.keyboard.press('Escape')
    expect(el('#delete-chat')).to_be_hidden()
    assert len(store.list())==3
    row('Японский').hover()
    row('Японский').locator('.pin-dialog').click()
    el('#toggle-chat-search').click()
    el('#chat-search').fill('Японский')
    expect(el('#dialog-list li')).to_have_count(1)
    remove('Японский')
    el('#confirm-delete-chat').click()
    expect(el('#no-dialogs')).to_have_text('Ничего не найдено.')
    expect(el('#prompt')).to_have_value('Черновик первого чата')
    assert b not in page.evaluate("localStorage.getItem('qwen-pinned-dialogs')")
    el('#toggle-chat-search').click()
    remove('Мой первый')
    el('#confirm-delete-chat').click()
    expect(el('#chat-title')).to_have_text('Новый чат')
    expect(el('#prompt')).to_have_value('')
    assert 'dialog=' not in page.url
    assert page.evaluate("key=>sessionStorage.getItem(key)",'qwen-draft:'+a) is None
    page.reload()
    expect(el('#dialog-list li')).to_have_count(1)
    assert store.list()[0]['id']==c
    page.set_viewport_size({'width':390,'height':844})
    if el('#navigation-body').is_hidden(): el('#toggle-navigation').click()
    remove('Урок')
    el('#delete-chat button[value=cancel]').click()
    expect(row('Урок')).to_be_visible()
    assert len(store.list())==1
    assert not errors, errors
    print('Browser checks passed')

if __name__=='__main__':
    health={'images':True,'loaded':True,'max_context':110592}
    with TemporaryDirectory() as tmp, LabServer(port=0,runs=Path(tmp)) as server, patch.object(server.jobs,'chat_port',return_value=1), patch('web.request_json',return_value=health), sync_playwright() as driver:
        Thread(target=server.serve_forever,daemon=True).start()
        browser=driver.chromium.launch(channel='chrome',headless=True,chromium_sandbox=True)
        try:
            check(server,browser.new_page(viewport={'width':1440,'height':870}))
        finally:
            browser.close()
            server.shutdown()
