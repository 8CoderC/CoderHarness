import { api } from './api.js';
import { highlightCode } from './reply-format.js';

// Only project displayable strings from the flat tool schema. The server validates the complete call.
export function liveArguments(name) {
  const fields = Object.create(null);
  let inString = false, escape = '', key = '', value = '', readingValue = false;
  let container, title, frame;
  function draw() {
    frame = null;
    const code = fields.new ?? fields.content ?? fields.html;
    if (code == null && fields.old == null) return;
    if (!frameElement.isConnected) return;
    title.textContent = [name === 'edit_file' ? 'Правка' : 'Пишет код', fields.path,
      (code ?? fields.old).length.toLocaleString('ru') + ' симв.'].filter(Boolean).join(' · ');
    frameElement.hidden = false;
    const follow = container.scrollHeight - container.scrollTop - container.clientHeight < 8;
    container.replaceChildren();
    for (const [source, kind] of [[fields.old, 'old'], [code, 'new']]) {
      if (source == null) continue;
      const block = document.createElement('code');
      block.className = kind;
      const visible = source.length > 8000 ? '…\n' + source.slice(-8000) : source;
      const language = name === 'browser' ? 'html' : fields.path?.split('.').at(-1);
      const highlighted = name !== 'edit_file' && highlightCode(visible, language);
      if (highlighted) block.innerHTML = highlighted;
      else block.textContent = visible;
      container.append(block);
    }
    if (follow) container.scrollTop = container.scrollHeight;
  }
  const frameElement = document.createElement('details');
  frameElement.className = 'tool-code';
  frameElement.hidden = frameElement.open = true;
  title = document.createElement('summary');
  container = document.createElement('pre');
  frameElement.append(title, container);
  return {
    element:frameElement,
    feed(part) {
      for (const ch of part) {
        if (!inString) {
          if (ch === '"') { inString = true; value = ''; }
          if (ch === ':') { key = value; readingValue = true; value = ''; }
          if (ch === ',') readingValue = false;
        } else if (escape) {
          escape += ch;
          if (escape[1] === 'u' && escape.length < 6) continue;
          try { value += JSON.parse('"' + escape + '"'); } catch { value += escape; }
          escape = '';
        } else if (ch === '\\') escape = ch;
        else if (ch === '"') inString = false;
        else value += ch;
        if (readingValue && ['path','old','new','content','html'].includes(key)) fields[key] = value;
      }
      frame ??= requestAnimationFrame(draw);
    },
    finish() {
      if (frame !== null) cancelAnimationFrame(frame);
      draw();
      frameElement.open = false;
      title.textContent = 'Код вызова';
      for (const node of container.children) {
        const source = node.className === 'old' ? fields.old : fields.new ?? fields.content ?? fields.html ?? '';
        if (source.length > 8000) node.textContent = source;
      }
    },
  };
}

export function savedDiff(change) {
  const details = document.createElement('details');
  details.className = 'tool-code';
  const title = document.createElement('summary');
  title.textContent = 'Итоговые изменения файла';
  details.append(title);
  details.ontoggle = async () => {
    if (!details.open || details.childElementCount > 1) return;
    const pre = document.createElement('pre');
    pre.textContent = 'Загрузка…';
    details.append(pre);
    try {
      const hunks = await api('/api/changes/' + change.id);
      pre.textContent = hunks.map(h => h.lines).join('\n⋯\n') || 'Пустой файл';
    } catch { pre.textContent = 'Изменения недоступны'; }
  };
  return details;
}
