import { api } from './api.js';
import { number } from './bench.js';
import { openFile } from './html-preview.js';

const el = id => document.getElementById(id);
const panel = el('changes-panel');
const list = el('changes-files');
const peek = el('change-peek');
const forms = new Intl.PluralRules('ru-RU');
let active, pending, hovering;

function node(tag, cls, text) {
  const item = document.createElement(tag);
  item.className = cls;
  if (text != null) item.textContent = text;
  return item;
}

function countLabel(n) {
  const words = { one: 'файл', few: 'файла', many: 'файлов' };
  return number(n) + ' ' + words[forms.select(n)];
}

function totals(files) {
  const added = files.reduce((n, file) => n + file.added, 0);
  const removed = files.reduce((n, file) => n + file.removed, 0);
  const result = node('span', 'change-counts');
  result.append(node('span', 'insertions', '+' + number(added)), node('span', 'deletions', '−' + number(removed)));
  result.setAttribute('aria-label', 'Добавлено строк ' + added + ', удалено ' + removed);
  return result;
}

function fileLabel(file) {
  const label = node('span', 'change-label');
  const split = file.path.lastIndexOf('/') + 1;
  label.append(node('span', 'change-kind', file.created ? 'A' : 'M'),
    node('bdi', 'change-name', file.path.slice(split)));
  if (split) label.append(node('bdi', 'change-folder', file.path.slice(0, split)));
  label.dataset.new = String(file.created);
  label.firstChild.setAttribute('aria-label', file.created ? 'Создан' : 'Изменён');
  return label;
}

function hidePeek() {
  clearTimeout(pending);
  hovering = null;
  peek.hidden = true;
  peek.replaceChildren();
}

function showPeek(button, file) {
  hidePeek();
  hovering = button;
  pending = setTimeout(async () => {
    let hunks;
    try { hunks = await api('/api/changes/' + file.id); } catch { return; }
    if (hovering !== button || !button.isConnected) return;
    const head = node('div', 'change-heading');
    head.append(node('bdi', 'change-path', file.path), totals([file]));
    peek.append(head, node('div', 'peek-caption', file.created ? 'Новый файл' : 'Изменённый файл'));
    const lines = hunks[0]?.lines.split('\n', 9) || [];
    for (const line of lines.slice(0, 8)) {
      const row = node('div', 'peek-line', line);
      row.dataset.op = line[0];
      peek.append(row);
    }
    if (lines.length > 8 || hunks.length > 1) peek.append(node('div', 'peek-caption', 'Открыть все изменения →'));
    peek.hidden = false;
    const rect = button.getBoundingClientRect();
    peek.style.left = Math.max(8, Math.min(rect.left, innerWidth - peek.offsetWidth - 8)) + 'px';
    const y = rect.top - peek.offsetHeight - 6;
    peek.style.top = Math.max(8, y >= 8 ? y : Math.min(innerHeight - peek.offsetHeight - 8, rect.bottom + 6)) + 'px';
  }, 400);
}

// Only materialize one page of long diffs at a time, including large new files.
function renderDiff(body, hunks) {
  if (!hunks.length) {
    body.textContent = 'Создан пустой файл';
    return;
  }
  let h = 0, offset = 0, lines, old, next;
  const more = node('button', 'button quiet diff-more', 'Показать ещё строки');
  more.type = 'button';
  function append() {
    const fragment = document.createDocumentFragment();
    for (let remaining = 500; h < hunks.length && remaining > 0; h++, offset = 0) {
      if (!offset) {
        const chunk = hunks[h];
        old = chunk.old;
        next = chunk.new;
        lines = chunk.lines.split('\n');
        if (h || old > 1 || next > 1) fragment.append(node('div', 'diff-gap', '⋯   без изменений   ⋯'));
      }
      while (offset < lines.length && remaining-- > 0) {
        const line = lines[offset++];
        const op = line[0];
        const row = node('div', 'diff-line');
        row.dataset.op = op;
        row.append(node('span', 'diff-number', op === '+' || op === '\\' ? '' : old++),
          node('span', 'diff-number', op === '-' || op === '\\' ? '' : next++),
          node('span', 'diff-sign', op === '\\' ? '' : op), node('code', '', line.slice(1)));
        fragment.append(row);
      }
      if (offset < lines.length) break;
    }
    body.append(fragment);
    if (h < hunks.length) body.append(more);
    else more.remove();
  }
  more.onclick = append;
  append();
}

function openChanges(origin, files, select, focus = true) {
  hidePeek();
  if (!el('html-preview').hidden) el('preview-close').click();
  if (!el('chat-panels').hidden) el('close-panels').click();
  if (active) active.origin.querySelector('.change-heading')?.setAttribute('aria-expanded', 'false');
  active = { origin, select };
  origin.querySelector('.change-heading').setAttribute('aria-expanded', 'true');
  panel.hidden = false;
  const total = el('changes-total');
  total.replaceChildren(countLabel(files.length), totals(files));
  list.replaceChildren();
  for (const file of files) {
    const section = node('details', 'diff-file');
    const header = node('summary', 'change-heading');
    header.append(fileLabel(file), totals([file]));
    header.title = file.path;
    const body = node('div', 'diff-body', 'Загрузка…');
    body.tabIndex = 0;
    section.append(header, body);
    section.ontoggle = async () => {
      if (!section.open || body.dataset.loaded) return;
      body.dataset.loaded = 'true';
      try {
        const hunks = await api('/api/changes/' + file.id);
        if (!body.isConnected) return;
        body.replaceChildren();
        renderDiff(body, hunks);
      } catch (error) {
        delete body.dataset.loaded;
        body.textContent = error.message;
      }
    };
    list.append(section);
    section.open = select ? select === file.id : files.length <= 5 || file === files[0];
    if (select === file.id) list.scrollTop = section.offsetTop;
  }
  if (focus) el('changes-close').focus({ preventScroll: true });
}

export function closeChanges(restore = false) {
  hidePeek();
  if (!active) return;
  const opener = active.origin.querySelector('.change-heading');
  opener?.setAttribute('aria-expanded', 'false');
  if (restore) opener?.focus({ preventScroll: true });
  active = null;
  panel.hidden = true;
  list.replaceChildren();
}

export function renderChanges(origin, files) {
  if (hovering && origin.contains(hovering)) hidePeek();
  origin.replaceChildren();
  origin.hidden = !files.length;
  if (!files.length) {
    if (active?.origin === origin) closeChanges();
    return;
  }
  origin.className = 'change-summary';
  const header = node('button', 'change-heading');
  header.type = 'button';
  header.setAttribute('aria-controls', 'changes-panel');
  header.setAttribute('aria-expanded', 'false');
  const allNew = files.every(file => file.created);
  const title = (forms.select(files.length) === 'one' ? (allNew ? 'Создан ' : 'Изменён ')
    : (allNew ? 'Создано ' : 'Изменено ')) + countLabel(files.length);
  header.append(node('strong', '', title), totals(files), node('span', 'change-link', 'Просмотр изменений →'));
  header.onclick = () => active?.origin === origin ? closeChanges() : openChanges(origin, files);
  const rows = node('div', 'changed-files');
  origin.append(header, rows);
  const pages = files.filter(file => /\.html?$/i.test(file.path));
  if (files.length > 3) {
    rows.hidden = true;
    const toggle = node('button', 'file-toggle', 'Показать список');
    toggle.type = 'button';
    toggle.onclick = () => {
      rows.hidden = !rows.hidden;
      toggle.textContent = rows.hidden ? 'Показать список' : 'Скрыть список';
    };
    const bar = node('div', 'file-shortcuts');
    bar.append(toggle);
    for (const file of pages.slice(0,2)) {
      const open = node('button', 'open-file', 'Открыть ' + file.path.split('/').pop());
      open.type = 'button';
      open.onclick = () => openFile(file, open).catch(error => { open.textContent = error.message; });
      bar.append(open);
    }
    origin.insertBefore(bar,rows);
  }
  for (const file of files) {
    const button = node('button', 'change-file');
    button.type = 'button';
    button.setAttribute('aria-controls', 'changes-panel');
    button.append(fileLabel(file), totals([file]));
    button.onclick = () => openChanges(origin, files, file.id);
    button.onmouseenter = () => showPeek(button, file);
    button.onfocus = () => { if (button.matches(':focus-visible')) showPeek(button, file); };
    button.onmouseleave = button.onblur = hidePeek;
    const row = node('div', 'change-row');
    const open = node('button', 'open-file', 'Открыть');
    open.type = 'button';
    open.title = 'Открыть ' + file.path;
    open.setAttribute('aria-label', open.title);
    open.onclick = async () => {
      hidePeek();
      try { await openFile(file, open); }
      catch (error) {
        const note = node('div', 'open-error', error.message);
        note.setAttribute('role','alert');
        row.nextElementSibling?.matches('.open-error') && row.nextElementSibling.remove();
        row.after(note);
      }
    };
    row.append(button, open);
    rows.append(row);
  }
  if (active?.origin === origin) openChanges(origin, files, files.find(f => f.id === active.select)?.id, false);
}

el('changes-close').onclick = () => closeChanges(true);
el('changes-wrap').onclick = event => {
  event.currentTarget.setAttribute('aria-pressed', String(list.classList.toggle('diff-wrap')));
};
document.addEventListener('scroll', hidePeek, { capture: true, passive: true });
window.addEventListener('resize', hidePeek);
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape' || event.defaultPrevented || document.querySelector('dialog[open]')) return;
  if (!peek.hidden) hidePeek();
  else if (active && el('chat-panels').hidden) closeChanges(true);
});
