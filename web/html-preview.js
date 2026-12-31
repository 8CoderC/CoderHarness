// Run generated pages only on request. Never give the frame the chat's origin.
import { codeFrame } from './reply-format.js';
import { installCapture } from './native-capture.js';
import { api } from './api.js';

const panel = document.getElementById('html-preview');
const stage = document.getElementById('preview-stage');
const source = document.getElementById('preview-source');
const view = document.getElementById('preview-view');
const codeMode = document.getElementById('preview-code');
const warning = document.getElementById('preview-error');
const expand = document.getElementById('preview-expand');
const back = document.getElementById('preview-prev');
const next = document.getElementById('preview-next');
const threeRoot = location.origin + '/three-0.160.0/';
function bootstrap(item) {
  const assets = item.base ? location.origin + item.base.split('/').slice(0,3).join('/') + '/' : '';
  const policy = "default-src 'none'; form-action 'none'; base-uri " + (assets || "'none'") +
    "; script-src 'unsafe-inline' " + threeRoot + " " + assets +
    "; style-src 'unsafe-inline' " + assets + "; img-src data: blob: " + assets +
    "; font-src data: " + assets + "; media-src data: blob: " + assets +
    (assets ? "; connect-src " + assets : '');
  const base = item.base ? '<base href="' + location.origin + item.base + '">' : '';
  const capture = item.session ? '<script>' + item.check + '\n;(' + installCapture.toString() + ')();</script>' : '';
  return `<meta http-equiv="Content-Security-Policy" content="${policy}"><meta name="referrer" content="no-referrer">${base}${capture}
<script>(() => {
  const report = value => parent.postMessage({ previewError: String(value).slice(0, 500) }, '*');
  addEventListener('error', event => {
    if (event.message) report(event.message);
    else if (event.target.tagName === 'SCRIPT') report('Не удалось загрузить скрипт ' + event.target.src);
  }, true);
  addEventListener('unhandledrejection', event => report(event.reason));
})();</script>`;
}
let active = null;
const el = id => document.getElementById(id);
const tabs = [];
const strip = el('page-tabs');
const tree = el('project-tree');
const files = el('show-files');
const pages = el('show-pages');
const standalone = { version:1, version_count:1 };
let state;
let dragged;
let recent = [];

function tabLabel(item) {
  return item.site ? item.title || item.path : item.path?.split('/').pop() || 'HTML · ' + item.turn.id;
}

function drawTabs() {
  strip.replaceChildren();
  for (const item of tabs) {
    const tab = document.createElement('div');
    tab.className = 'page-tab';
    tab.draggable = true;
    tab.ondragstart = e => {
      dragged = item;
      e.dataTransfer.setData('text/plain',tabLabel(item));
      e.dataTransfer.effectAllowed = 'move';
    };
    tab.ondragend = () => { dragged = null; };
    tab.ondragover = e => { if (dragged) e.preventDefault(); };
    tab.ondrop = e => {
      e.preventDefault();
      if (dragged) move(dragged, tabs.indexOf(item));
      dragged = null;
    };
    const select = document.createElement('button');
    select.type = 'button';
    select.textContent = tabLabel(item);
    select.title = (item.path || select.textContent) + ' · Alt + ← / → для перемещения';
    select.setAttribute('aria-pressed', String(tree.hidden && item === active));
    select.onclick = () => activate(item);
    select.onkeydown = e => {
      if (e.altKey && ['ArrowLeft','ArrowRight'].includes(e.key)) {
        e.preventDefault();
        move(item, tabs.indexOf(item) + (e.key === 'ArrowLeft' ? -1 : 1));
        strip.children[tabs.indexOf(item)].firstChild.focus();
      }
    };
    const close = document.createElement('button');
    close.type = 'button';
    close.textContent = '×';
    close.title = 'Закрыть ' + select.textContent;
    close.setAttribute('aria-label', close.title);
    close.onclick = () => removeTab(item);
    tab.append(select,close);
    strip.append(tab);
  }
  strip.hidden = !tabs.length;
  strip.querySelector('[aria-pressed=true]')?.scrollIntoView({block:'nearest',inline:'nearest'});
}
function move(item, index) {
  if (index < 0 || index >= tabs.length) return;
  tabs.splice(tabs.indexOf(item),1);
  tabs.splice(index,0,item);
  drawTabs();
}

function removeTab(item) {
  const index = tabs.indexOf(item);
  dispose(item);
  item.button?.setAttribute('aria-expanded','false');
  tabs.splice(index,1);
  if (!item.site) recent = [item,...recent.filter(t => t.key !== item.key)].slice(0,8);
  item.frame = item.ready = null;
  if (item === active) {
    active = tabs[Math.min(index,tabs.length-1)] || null;
    if (tree.hidden) return active ? activate(active) : showTree(false);
  }
  drawTabs();
}

function reveal(mode) {
  if (!el('changes-panel').hidden) el('changes-close').click();
  if (!el('chat-panels').hidden) el('close-panels').click();
  panel.hidden = false;
  files.setAttribute('aria-pressed',String(mode === 'files'));
  pages.setAttribute('aria-pressed',String(mode === 'pages'));
  tree.hidden = mode === 'tab';
  el('site-open').hidden = mode !== 'pages';
  el('preview-save').hidden = codeMode.hidden = view.hidden = !tree.hidden || !!active?.site;
  el('preview-reload').hidden = mode === 'pages' || (tree.hidden && !!active?.site);
  el('preview-versions').hidden = !tree.hidden || !(active?.turn.version_count > 1);
  warning.hidden = true;
  source.replaceChildren();
  source.hidden = stage.hidden = !tree.hidden;
  for (const item of tabs) {
    if (item.frame) item.frame.hidden = item !== active;
    item.button?.setAttribute('aria-expanded',String(tree.hidden && item === active));
  }
  drawTabs();
}

function requestFiles(path, open=false) {
  return api('/api/project-files', {dialog:state.dialog?.id, project:state.project,
    folder:state.folder?.token, path, open});
}

async function directory(container, path) {
  container.textContent = 'Загрузка…';
  try {
    const result = await requestFiles(path);
    if (!container.isConnected) return;
    if (path === '.') el('preview-filename').textContent = result.root;
    container.textContent = result.entries.length ? '' : 'Пустая папка';
    for (const entry of result.entries) {
      const folder = entry.endsWith('/');
      const name = entry.replace(/\/$/,'');
      const relative = path === '.' ? name : path + '/' + name;
      if (folder) {
        const details = document.createElement('details');
        const label = document.createElement('summary');
        label.textContent = name;
        const body = document.createElement('div');
        details.append(label,body);
        details.ontoggle = () => { if (details.open) directory(body,relative); };
        container.append(details);
      } else {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = name;
        button.title = relative;
        button.disabled = entry === '… (первые 200)';
        button.onclick = async () => {
          try {
            const data = await requestFiles(relative,true);
            if (button.isConnected && !tree.hidden && !panel.hidden) openData(data,button,'file:' + relative);
          } catch (e) {
            warning.textContent = e.message;
            warning.hidden = false;
          }
        };
        container.append(button);
      }
    }
  } catch (e) { container.textContent = e.message; }
}

function showTree(project) {
  reveal(project ? 'files' : 'pages');
  tree.replaceChildren();
  el('preview-filename').textContent = project ? 'Файлы проекта' : 'Страницы';
  if (project) {
    const body = document.createElement('div');
    tree.append(body);
    directory(body,'.');
  } else {
    if (!tabs.length && !recent.length) tree.textContent = 'Здесь появятся открытые страницы и файлы.';
    for (const group of [tabs,recent]) {
      if (!group.length) continue;
      const heading = document.createElement('h3');
      heading.textContent = group === tabs ? 'Открыты' : 'Недавно закрыты';
      tree.append(heading);
      for (const item of group) {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = item.path || tabLabel(item);
        button.onclick = () => group === tabs ? activate(item) : openPreview(item);
        tree.append(button);
      }
    }
  }
}
export function setupPages(chat) {
  state = chat;
  for (const button of [files,pages]) button.onclick = () =>
    !tree.hidden && button.getAttribute('aria-pressed') === 'true' ? closePreview(true) : showTree(button === files);
}

function showCode(value) {
  if (value && !source.firstChild) {
    const pre = document.createElement('pre');
    const code = document.createElement('code');
    code.className = 'language-' + (active.language || 'html');
    code.textContent = active.html;
    pre.append(code);
    source.append(codeFrame(pre));
  }
  // Keep the existing frame and its camera, animation and input state.
  source.hidden = !value;
  stage.hidden = value;
  active.code = value;
  view.setAttribute('aria-pressed', String(!value));
  codeMode.setAttribute('aria-pressed', String(value));
  document.getElementById('preview-reload').hidden = value;
}
view.onclick = () => showCode(false);
codeMode.onclick = () => showCode(true);

// Redirect only the pinned Three distribution, including imports made by project JS.
function localModules(html) {
  return html.replace(/https:\/\/(?:unpkg\.com\/|cdn\.jsdelivr\.net\/npm\/)three@0\.160\.0\//g,threeRoot);
}
function moduleMap(html) {
  const imports = {
    'https://unpkg.com/three@0.160.0/':threeRoot,
    'https://cdn.jsdelivr.net/npm/three@0.160.0/':threeRoot,
    'three/addons/':threeRoot + 'examples/jsm/',
    'three/examples/jsm/':threeRoot + 'examples/jsm/',
    three:threeRoot + 'build/three.module.js',
  };
  for (const match of html.matchAll(/<script\b[^>]*type\s*=\s*["']?importmap["']?[^>]*>([\s\S]*?)<\/script>/gi)) {
    try { for (const key of Object.keys(JSON.parse(match[1]).imports)) delete imports[key]; } catch { /* Browser reports invalid maps. */ }
  }
  return '<script type="importmap">' + JSON.stringify({imports}) + '</script>';
}
function run() {
  if (!tree.hidden) return showTree(true);
  if (active.site) return userSite(active,{action:'screenshot'});
  warning.hidden = true;
  active.error = '';
  const frame = document.createElement('iframe');
  frame.title = 'Результат HTML';
  frame.setAttribute('sandbox', 'allow-scripts');
  frame.setAttribute('allow', "camera 'none'; microphone 'none'; display-capture 'none'");
  frame.referrerPolicy = 'no-referrer';
  const html = localModules(active.html);
  const prefix = html.match(/^\s*(?:<!doctype\s+html[^>]*>\s*)?(?:<html\b[^>]*>\s*)?(?:<head\b[^>]*>\s*)?/i)[0];
  active.ready = new Promise(resolve => { frame.onload = () => resolve(frame); });
  frame.srcdoc = prefix + bootstrap(active) + moduleMap(html) + html.slice(prefix.length);
  active.frame?.remove();
  active.frame = frame;
  stage.append(frame);
}

window.addEventListener('message', event => {
  const item = tabs.find(t => t.frame?.contentWindow === event.source);
  if (!item || typeof event.data?.previewError !== 'string' || item.error) return;
  item.error = 'Ошибка страницы · ' + event.data.previewError.slice(0,500);
  if (active === item && tree.hidden) {
    warning.textContent = item.error;
    warning.hidden = false;
  }
});

function setExpanded(value) {
  panel.classList.toggle('expanded', value);
  expand.setAttribute('aria-pressed', String(value));
  expand.title = value ? 'Свернуть' : 'Развернуть';
  expand.setAttribute('aria-label', expand.title + ' предпросмотр');
}

export function closePreview(restoreFocus = false) {
  panel.hidden = true;
  setExpanded(false);
  pages.setAttribute('aria-pressed','false');
  files.setAttribute('aria-pressed','false');
  active?.button?.setAttribute('aria-expanded','false');
  if (restoreFocus) (active?.button?.isConnected ? active.button : pages).focus({preventScroll:true});
  else {
    active = null;
    recent = [];
    tabs.forEach(dispose);
    tabs.length = 0;
    for (const box of [tree,stage,strip,source]) box.replaceChildren();
  }
}

export function syncPreviewControls() {
  if (!active) return;
  const arrows = active.reply?.actions.querySelectorAll('.version-picker button') || [];
  back.disabled = !arrows.length || arrows[0].disabled;
  next.disabled = !arrows.length || arrows[1].disabled;
}

function activate(item) {
  active = item;
  reveal('tab');
  pages.setAttribute('aria-pressed','true');
  const filename = el('preview-filename');
  filename.textContent = item.path || '';
  filename.title = item.current ? 'Текущая версия из рабочей папки · ' + item.path : item.path || '';
  if (item.site) {
    if (item.error) { warning.hidden = false; warning.textContent = item.error; }
    el('preview-reload').hidden = false;
    el('preview-reload').title = 'Обновить снимок сайта';
    return;
  }
  el('preview-reload').title = 'Запустить заново';
  view.hidden = !!item.language;
  el('preview-save').querySelector('span').textContent = item.language ? 'Скачать' : 'HTML';
  el('preview-number').textContent = item.turn.version + ' / ' + item.turn.version_count;
  showCode(item.code || !!item.language);
  syncPreviewControls();
  if (!item.language && !item.frame) run();
  if (item.error) {
    warning.textContent = item.error;
    warning.hidden = false;
  }
}

function openPreview(item) {
  item.key ??= item.reply ? 'turn:' + item.turn.id : 'preview:' + item.path;
  recent = recent.filter(t => t.key !== item.key);
  const index = tabs.findIndex(t => t.key === item.key);
  if (index >= 0) {
    const previous = tabs[index];
    previous.button?.setAttribute('aria-expanded','false');
    if (previous.html === item.html && !item.session && !item.current && !item.site) {
      Object.assign(previous,item);
      return activate(previous);
    }
    previous.frame?.remove();
    item.code = !!item.reply && previous.code;
    tabs[index] = item;
  } else tabs.push(item);
  activate(item);
}

function openData(data,button,key) {
  const ext = data.path.split('.').pop().toLowerCase();
  openPreview({key,html:data.source,path:data.path,base:data.base,current:data.current,button,turn:standalone,
    language:/^html?$/.test(ext) ? '' : (/^[a-z0-9]+$/.test(ext) ? ext : 'plaintext')});
}

export async function openFile(file, button) {
  const data = await api('/api/file-preview', { id:file.id });
  if (!button.isConnected) return;
  openData(data,button,'change:' + file.id);
}

let sceneCheck;
export async function performAction(request) {
  const { token, session, html, path, base, ...cmd } = request;
  let result;
  try {
    if (cmd.action === 'site') {
      result = await website(session,cmd.command);
      return api('/api/preview-result', { token, result });
    }
    if (cmd.action === 'open') {
      sceneCheck ??= await (await fetch('/scene-check.js')).text();
      openPreview({ html, path, base, session, turn:standalone, check:sceneCheck });
    }
    const item = tabs.find(t => t.session === session);
    if (item && (item !== active || panel.hidden || !tree.hidden)) activate(item);
    if (active?.session !== session) throw Error('Предпросмотр закрыт или заменён. Открой страницу снова.');
    showCode(false);
    const frame = await active.ready;
    if (!frame.isConnected) throw Error('Страница закрыта.');
    result = await new Promise((resolve, reject) => {
      const channel = new MessageChannel();
      const timer = setTimeout(() => {
        channel.port1.close();
        reject(Error('Страница не ответила вовремя.'));
      }, 35000);
      channel.port1.onmessage = event => {
        clearTimeout(timer);
        channel.port1.close();
        resolve(event.data);
      };
      frame.contentWindow.postMessage({ qwenTool:cmd }, '*', [channel.port2]);
    });
  } catch (error) {
    result = {error:error.message};
  }
  await api('/api/preview-result', { token, result });
}

export function attachPreview(reply, turn) {
  const current = active?.reply && active.turn.id === turn.id && !panel.hidden && tree.hidden;
  const code = [...reply.content.querySelectorAll('pre > code')].find(node =>
    /^\s*(?:<!doctype\s+html[\s>]|<html[\s>])/i.test(node.textContent) ||
    node.matches('.language-html, .language-htm'));
  let html = code?.textContent;
  if (!html && turn.html) {
    html = turn.answer.match(/(?:<!doctype\s+html\b|<html\b)[\s\S]*?<\/html\s*>/i)?.[0];
  }
  if (!html?.trim() || !['finished', 'length'].includes(turn.status)) {
    if (current) removeTab(active);
    return;
  }
  const button = document.createElement('button');
  button.className = 'button quiet open-preview';
  button.type = 'button';
  button.title = 'Предпросмотр HTML';
  button.setAttribute('aria-label', button.title);
  button.setAttribute('aria-controls', panel.id);
  button.setAttribute('aria-expanded', 'false');
  button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg><span>Предпросмотр</span>';
  const item = { reply, turn, html, button };
  button.onclick = () => !panel.hidden && tree.hidden && active?.button === button ? closePreview(true) : openPreview(item);
  const toolbar = code?.closest('.code-frame')?.querySelector('.code-toolbar');
  if (toolbar) toolbar.querySelector('.code-wrap').after(button);
  else reply.actions.prepend(button);
  if (current) openPreview(item);
}

back.onclick = () => active?.reply.actions.querySelector('.version-picker button:first-child')?.click();
next.onclick = () => active?.reply.actions.querySelector('.version-picker button:last-child')?.click();
expand.onclick = () => setExpanded(!panel.classList.contains('expanded'));
document.getElementById('preview-close').onclick = () => closePreview(true);
document.getElementById('preview-reload').onclick = run;
document.getElementById('preview-save').onclick = () => {
  const url = URL.createObjectURL(new Blob([active.html], { type: 'text/html;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = active.path?.split('/').pop() || 'Qwen-' + active.turn.id + '-v' + active.turn.version + '.html';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape' || panel.hidden || document.querySelector('dialog[open]') ||
      !document.getElementById('chat-panels').hidden || event.defaultPrevented) return;
  if (panel.classList.contains('expanded')) setExpanded(false);
  else closePreview(true);
  event.preventDefault();
});

function dispose(item) {
  item.frame?.remove();
  if (item.tab) api('/api/site',{action:'close',tab:item.tab}).catch(() => {});
}

async function website(session, command) {
  let item = tabs.find(t => t.site && t.session === session);
  if (command.action === 'open') {
    const frame = document.createElement('img');
    frame.className = 'site-image';
    frame.alt = 'Загружаю сайт…';
    frame.draggable = false;
    item = {session,frame,site:true,key:'site:' + session,path:command.url,turn:standalone};
    stage.append(frame);
    openPreview(item);
    frame.onclick = event => {
      const rect = frame.getBoundingClientRect();
      userSite(item,{action:'click', x:Math.floor((event.clientX-rect.left)*frame.naturalWidth/rect.width),
        y:Math.floor((event.clientY-rect.top)*frame.naturalHeight/rect.height)});
    };
    frame.onwheel = event => {
      event.preventDefault();
      if (!item.loading) userSite(item,{action:'scroll',delta:Math.sign(event.deltaY)*420});
    };
  } else {
    if (!item || !item.tab) throw Error('Откройте сайт заново.');
    if (item.loading) throw Error('Идёт загрузка сайта.');
    if (command.url && command.url !== item.path) throw Error('Сайт изменился. Открой страницу заново.');
    activate(item);
  }
  item.loading = true;
  item.frame.setAttribute('aria-busy','true');
  try {
    const {tab,...result} = await api('/api/site',{...command,tab:item.tab,width:stage.clientWidth,height:stage.clientHeight});
    item.tab = tab;
    if (!tabs.includes(item)) {
      dispose(item);
      throw Error('Вкладка закрыта.');
    }
    item.path = result.url;
    item.title = result.title;
    item.error = '';
    item.frame.alt = result.title;
    item.frame.src = result.image;
    if (active === item && tree.hidden) activate(item);
    return result;
  } catch (error) {
    item.error = error.message;
    if (active === item && tree.hidden) {
      warning.textContent = error.message;
      warning.hidden = false;
    }
    if (!item.tab) item.frame.alt = 'Не удалось открыть сайт';
    throw error;
  } finally {
    item.loading = false;
    item.frame.removeAttribute('aria-busy');
  }
}
async function userSite(item, command) {
  try { await website(item?.session || crypto.randomUUID(),command); }
  catch (e) {
    if (!item || active === item) {
      warning.textContent = e.message;
      warning.hidden = false;
    }
  }
}
el('site-open').onsubmit = event => {
  event.preventDefault();
  const input = event.target.querySelector('input');
  userSite(null,{action:'open',url:input.value});
  input.value = '';
};
