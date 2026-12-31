import { actionLabel } from './agent.js';
import { liveArguments, savedDiff } from './tool-code.js';

const viewer = document.createElement('dialog');
viewer.id = 'shot-viewer';
viewer.setAttribute('aria-label', 'Снимок для Qwen');
viewer.innerHTML = '<header><strong></strong><a hidden download>Скачать</a><button class="button quiet" type="button">Закрыть</button></header>' +
  '<div><img alt="Снимок страницы"></div>';
document.body.append(viewer);
const full = viewer.querySelector('img');
const download = viewer.querySelector('a');
viewer.querySelector('button').onclick = () => viewer.close();
viewer.onclick = e => { if (e.target === viewer) viewer.close(); };
viewer.onclose = () => {
  full.removeAttribute('src');
  full.classList.remove('actual');
  viewer.classList.remove('attachment-viewer');
  download.hidden = true;
  download.removeAttribute('href');
};
full.onclick = () => full.classList.toggle('actual');

export function viewImage(src, caption, original) {
  viewer.querySelector('strong').textContent = caption;
  viewer.setAttribute('aria-label', caption);
  viewer.classList.toggle('attachment-viewer', !!original);
  if (original) {
    download.href = original;
    download.hidden = false;
  }
  full.alt = caption;
  full.src = src;
  viewer.showModal();
  full.parentElement.scrollTo(0, 0);
}

export function showTool(reply, action, pending = false, change = null) {
  const row = reply.pendingTool ?? document.createElement('div');
  if (!reply.pendingTool && pending && ['write_file','edit_file','browser'].includes(action.name)) {
    reply.liveCode = liveArguments(action.name);
  }
  if (!pending) reply.liveCode?.finish();
  row.className = 'tool-entry';
  row.dataset.tool = action.clarification ? 'clarification' : action.name;
  row.toggleAttribute('data-pending', pending);
  row.toggleAttribute('data-error', !!action.error);
  row.replaceChildren();
  const label = document.createElement('div');
  const title = actionLabel({ ...action, screenshot: false, warnings: [] });
  const description = document.createElement('span');
  description.textContent = title;
  label.append(description);
  if (action.lines != null) {
    const counts = document.createElement('span');
    counts.className = 'change-counts';
    const added = document.createElement('span');
    added.className = 'insertions';
    added.textContent = '+' + action.lines;
    counts.append(added);
    if (action.removed != null) {
      const removed = document.createElement('span');
      removed.className = 'deletions';
      removed.textContent = '−' + action.removed;
      counts.append(removed);
    }
    label.append(counts);
  }
  if (reply.liveCode) label.append(reply.liveCode.element);
  else if (change && ['write_file','edit_file'].includes(action.name)) label.append(savedDiff(change));
  if (!pending) reply.liveCode = null;
  if (action.chars != null) description.append(' · ' + action.chars.toLocaleString('ru') + ' симв.');
  if (action.entries?.length) {
    const detail = document.createElement('details');
    const summary = document.createElement('summary');
    summary.textContent = action.entries.slice(0, 3).join(', ') + (action.entries.length > 3 ? '…' : '');
    const pre = document.createElement('pre');
    pre.textContent = action.entries.join('\n');
    detail.append(summary, pre);
    label.append(detail);
  }
  if (action.shot) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'tool-shot';
    const image = document.createElement('img');
    image.alt = 'Открыть снимок Qwen';
    image.loading = 'lazy';
    image.src = '/api/shots/' + action.shot;
    button.append(image);
    const scale = action.scale || 1;
    const caption = 'Снимок для Qwen · ' + action.width * scale + ' × ' + action.height * scale;
    button.title = caption;
    button.onclick = () => viewImage(image.src, caption);
    const detail = document.createElement('small');
    detail.textContent = caption;
    label.append(detail);
    row.append(button);
  } else if (action.screenshot) {
    const detail = document.createElement('small');
    detail.textContent = 'Снимок не сохранён';
    label.append(detail);
  }
  if (action.clip) {
    const play = document.createElement('button');
    play.type = 'button';
    play.className = 'open-clip';
    play.textContent = '▶ Видео для Qwen';
    play.onclick = () => {
      const video = document.createElement('video');
      video.src = '/api/clips/' + action.clip;
      video.controls = video.loop = video.muted = true;
      viewer.querySelector('strong').textContent = 'Видео для Qwen';
      viewer.setAttribute('aria-label', 'Видео для Qwen');
      full.hidden = true;
      full.after(video);
      viewer.addEventListener('close', () => {
        video.pause();
        video.remove();
        full.hidden = false;
      }, {once:true});
      viewer.showModal();
      video.play().catch(() => {});
    };
    label.append(play);
  }
  if (action.motion) {
    const note = document.createElement('small');
    note.textContent = action.motion;
    label.append(note);
  }
  if (action.risks) {
    const detail = document.createElement('details');
    const summary = document.createElement('summary');
    summary.textContent = 'Требует проверки · ' + action.risks.split('.')[0].slice(0, 70);
    detail.className = 'tool-warning';
    detail.append(summary, action.risks);
    label.append(detail);
  }
  for (const warning of action.warnings || []) {
    const note = document.createElement('small');
    note.className = 'tool-warning';
    note.textContent = warning;
    label.append(note);
  }
  if (action.geometry || action.diagnostics) {
    const detail = document.createElement('details');
    const summary = document.createElement('summary');
    summary.textContent = action.geometry ? 'Проверка 3D · риск Z-fighting' : 'Проверка 3D';
    if (action.geometry) detail.className = 'tool-warning';
    detail.append(summary, [action.diagnostics, action.geometry].filter(Boolean).join(' '));
    label.append(detail);
  }
  row.append(label);
  // The streamed preamble is still in the answer slot until the update arrives.
  if (pending && reply.text) reply.content.after(row);
  else if (row.nextElementSibling !== reply.activity.panel) reply.activity.panel.before(row);
  reply.pendingTool = pending ? row : null;
  if (!pending && !action.error && ['list_files','read_file'].includes(action.name)) {
    const previous = row.previousElementSibling;
    let group = previous?.matches('.tool-group') ? previous : null;
    if (previous?.matches('.tool-entry:is([data-tool=read_file],[data-tool=list_files]):not([data-error])')) {
      group = document.createElement('details');
      group.className = 'tool-group';
      previous.before(group);
      group.append(document.createElement('summary'), previous);
    }
    if (group) {
      group.append(row);
      group.firstChild.textContent = 'Изучены файлы и папки · ' + (group.childElementCount - 1);
    }
  }
}
