import { element } from './chat-view.js';

const IMAGE_EXTENSIONS = new Map([
  ['image/png', '.png'],
  ['image/jpeg', '.jpg'],
  ['image/webp', '.webp'],
]);

function pastedImage(clipboard) {
  if (!clipboard) return null;
  for (const file of clipboard.files) {
    if (file.type.startsWith('image/')) return file;
  }
  for (const item of clipboard.items) {
    if (item.kind !== 'file' || !item.type.startsWith('image/')) continue;
    const file = item.getAsFile();
    if (file) return file;
  }
  return null;
}

export function createComposer(prompt, { onFile, onInput, report }) {
  const form = element('composer');
  const expand = element('expand-prompt');
  const chat = element('chat');
  let dragDepth = 0;

  function isFileDrag(event) {
    const transfer = event.dataTransfer;
    return !chat.hidden && transfer && (transfer.files.length > 0 || transfer.types.includes('Files'));
  }

  function clearDrag() {
    dragDepth = 0;
    form.removeAttribute('data-file-drag');
  }

  function refresh() {
    expand.hidden = !form.hasAttribute('data-expanded') && prompt.scrollHeight <= prompt.clientHeight + 1;
  }

  function setExpanded(expanded) {
    form.toggleAttribute('data-expanded', expanded);
    expand.setAttribute('aria-expanded', String(expanded));
    const label = expanded ? 'Свернуть поле сообщения' : 'Развернуть поле сообщения';
    expand.setAttribute('aria-label', label);
    expand.title = label;
    refresh();
  }

  expand.onclick = () => {
    setExpanded(!form.hasAttribute('data-expanded'));
    prompt.focus({ preventScroll: true });
  };
  form.addEventListener('keydown', event => {
    if (event.key === 'Escape' && form.hasAttribute('data-expanded')) {
      event.preventDefault();
      setExpanded(false);
      prompt.focus({ preventScroll: true });
    }
  });
  prompt.addEventListener('input', () => {
    refresh();
    onInput();
  });
  new ResizeObserver(refresh).observe(prompt);

  document.addEventListener('paste', event => {
    if (chat.hidden || form.closest('[inert]') || document.querySelector('dialog[open]')) return;
    const target = event.target;
    if (target !== prompt && target instanceof Element && target.closest('input, textarea, [contenteditable]')) return;
    const image = pastedImage(event.clipboardData);
    if (!image) return;

    event.preventDefault();
    const extension = IMAGE_EXTENSIONS.get(image.type);
    if (!extension) {
      report(new Error('Для вставки из буфера выберите изображение PNG, JPEG или WebP.'));
      return;
    }
    const file = new File([image], 'Изображение из буфера' + extension, { type: image.type });
    void onFile(file).catch(report);
  });

  document.addEventListener('dragenter', event => {
    if (!isFileDrag(event)) return;
    event.preventDefault();
    dragDepth += 1;
    form.setAttribute('data-file-drag', '');
  });
  document.addEventListener('dragover', event => {
    if (!isFileDrag(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
  });
  document.addEventListener('dragleave', () => {
    if (dragDepth && --dragDepth === 0) clearDrag();
  });
  document.addEventListener('dragend', clearDrag);
  document.addEventListener('drop', event => {
    clearDrag();
    if (!isFileDrag(event)) return;
    event.preventDefault();
    const files = event.dataTransfer.files;
    if (files.length !== 1) {
      report(new Error(files.length ? 'Перетащите один файл за раз.' : 'Не удалось прочитать перетащенный файл.'));
      return;
    }
    void onFile(files[0]).catch(report);
  });

  return { refresh, collapse: () => setExpanded(false) };
}
