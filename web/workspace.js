// Window controls are independent of the lifetime of a generation.
import { element } from './chat-view.js';

function configureSplitter(panel) {
  const monitor = panel.id === 'chat-panels';
  const key = monitor ? 'qwen-monitor-width' : 'qwen-preview-width';
  const property = monitor ? '--monitor-width' : '--preview-width';
  const workspace = panel.closest('.workspace');
  const handle = document.createElement('div');
  handle.id = panel.id === 'html-preview' ? 'preview-resize' : panel.id + '-resize';
  handle.className = 'panel-resize';
  handle.tabIndex = 0;
  handle.setAttribute('role', 'separator');
  handle.setAttribute('aria-controls', panel.id);
  handle.setAttribute('aria-orientation', 'vertical');
  handle.setAttribute('aria-label', 'Ширина панели «' + panel.getAttribute('aria-label') + '»');
  handle.title = 'Изменить ширину · двойной щелчок для сброса';
  panel.prepend(handle);

  function resize(width) {
    workspace.style.setProperty(property, Math.max(1, width) + 'px');
  }
  const saved = Number(localStorage.getItem(key));
  if (saved > 0) resize(saved);
  function saveSize() {
    if (panel.hidden) return;
    resize(panel.offsetWidth);
    localStorage.setItem(key, String(panel.offsetWidth));
  }
  function resetSize() {
    workspace.style.removeProperty(property);
    localStorage.removeItem(key);
  }
  new ResizeObserver(() => {
    if (!handle.offsetWidth) return;
    const width = panel.offsetWidth;
    handle.setAttribute('aria-valuemax', String(workspace.offsetWidth));
    handle.setAttribute('aria-valuenow', String(width));
    handle.setAttribute('aria-valuetext', width + ' пикселей');
  }).observe(panel);
  let start;
  handle.onpointerdown = event => {
    if (event.button !== 0 || !event.isPrimary) return;
    start = event.clientX + panel.offsetWidth;
    handle.setPointerCapture(event.pointerId);
    panel.classList.add('resizing');
  };
  handle.onpointermove = event => {
    if (handle.hasPointerCapture(event.pointerId)) resize(start - event.clientX);
  };
  handle.onlostpointercapture = () => {
    panel.classList.remove('resizing');
    saveSize();
  };
  handle.ondblclick = resetSize;
  handle.onkeydown = event => {
    if (event.key === 'Home') return resetSize();
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    resize(panel.offsetWidth + (event.key === 'ArrowLeft' ? 24 : -24));
    saveSize();
  };
}

function configureAppearance() {
  const system = matchMedia('(prefers-color-scheme: light)');
  const theme = element('theme');
  const size = element('font-size');
  theme.value = localStorage.getItem('qwen-theme') || 'dark';
  size.value = localStorage.getItem('qwen-size') || 'normal';
  function apply() {
    document.documentElement.dataset.theme = theme.value === 'system'
      ? (system.matches ? 'light' : 'dark') : theme.value;
    document.documentElement.dataset.size = size.value;
  }
  theme.onchange = () => { localStorage.setItem('qwen-theme', theme.value); apply(); };
  size.onchange = () => { localStorage.setItem('qwen-size', size.value); apply(); };
  system.addEventListener('change', apply);
  apply();
}

function configureLimit() {
  const toggle = element('toggle-limit');
  const controls = document.querySelector('.token-limit');
  const input = element('token-limit');
  function show(open) {
    controls.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
    if (open) input.focus();
  }
  toggle.onclick = () => show(controls.hidden);
  input.addEventListener('invalid', () => show(true));
  input.addEventListener('keydown', event => {
    if (event.key === 'Enter') { show(false); element('prompt').focus(); }
  });
  document.addEventListener('click', event => {
    if (!event.target.closest('.limit-wrap')) show(false);
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !controls.hidden) {
      event.preventDefault();
      show(false);
      toggle.focus();
    }
  });
}

export function configureWorkspace() {
  document.querySelectorAll('.side-preview, .chat-panels').forEach(configureSplitter);
  configureAppearance();
  configureLimit();
  const monitor = element('chat-panels');
  const toggle = element('toggle-chat-panels');
  function setPanel(open) {
    monitor.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
    if (open) element('close-panels').focus({ preventScroll: true });
    else toggle.focus();
  }
  toggle.onclick = () => setPanel(monitor.hidden);
  element('context-toggle').onclick = toggle.onclick;
  element('close-panels').onclick = () => setPanel(false);
  const settings = element('preferences');
  element('open-settings').onclick = () => settings.showModal();
  element('close-settings').onclick = () => settings.close();
  element('close-bench').onclick = () => element('bench-modal').close();
  for (const modal of document.querySelectorAll('dialog')) {
    modal.addEventListener('click', event => {
      const box = modal.getBoundingClientRect();
      if (event.target === modal && (event.clientX < box.left || event.clientX > box.right ||
          event.clientY < box.top || event.clientY > box.bottom)) modal.close();
    });
  }
  for (const example of document.querySelectorAll('[data-draft]')) {
    example.onclick = () => {
      const prompt = element('prompt');
      if (prompt.value) return;
      prompt.value = example.dataset.draft + '\n';
      prompt.dispatchEvent(new Event('input'));
      prompt.focus();
    };
  }
  document.addEventListener('keydown', event => {
    if (event.defaultPrevented || document.querySelector('dialog[open]') || event.isComposing) return;
    if (event.key === 'Escape' && !monitor.hidden) return setPanel(false);
    if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
    const key = event.shiftKey ? {KeyO: 'clear', KeyS: 'toggle-chat-panels'} : {KeyB: 'toggle-navigation'};
    if (!key[event.code]) return;
    event.preventDefault();
    element(key[event.code]).click();
  });
}
