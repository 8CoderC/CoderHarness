import { api } from './api.js';
import { element } from './chat-view.js';

const SEARCH_DELAY_MS = 180;
const date = new Intl.DateTimeFormat('ru', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });

function age(updated) {
  const minutes = Math.floor((Date.now() - new Date(updated)) / 60000);
  if (minutes < 1) return 'сейчас';
  if (minutes < 60) return minutes + ' мин';
  if (minutes < 1440) return Math.floor(minutes / 60) + ' ч';
  return Math.floor(minutes / 1440) + ' д';
}

function navigationIcon(shape) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  const path = document.createElementNS(ns, 'path');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  path.setAttribute('d', shape);
  svg.append(path);
  return svg;
}

export function createNavigation({ openDialog, deleteDialog, selectProject, createProject, report }) {
  const root = element('chat');
  const toggle = element('toggle-navigation');
  const nav = element('navigation-body');
  const form = element('project-form');
  const projectName = element('project-name');
  const projectToggle = element('new-project');
  const searchInput = element('chat-search');
  const searchToggle = element('toggle-chat-search');
  const narrow = matchMedia('(max-width: 46rem)');
  let locked = false;
  let view = { dialogs: [], projectId: null, dialogId: null };
  let matches = null;
  let searchTimer;
  let searchVersion = 0;

  function setCollapsed(collapsed) {
    const returnFocus = collapsed && nav.contains(document.activeElement);
    nav.hidden = collapsed;
    root.classList.toggle('navigation-collapsed', collapsed);
    toggle.setAttribute('aria-expanded', String(!collapsed));
    toggle.setAttribute('aria-label', collapsed ? 'Показать проекты и чаты' : 'Свернуть проекты и чаты');
    if (returnFocus) toggle.focus();
  }

  function setProjectForm(open) {
    projectToggle.setAttribute('aria-expanded', String(open));
    form.hidden = !open;
    if (open) projectName.focus();
  }

  function item(title, detail, state, action) {
    const node = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'button quiet navigation-link';
    button.setAttribute(state.attribute, String(state.selected));
    button.title = detail ? title + '\n' + detail : title;
    button.disabled = locked;
    button.onclick = action;
    if (!detail) button.append(navigationIcon('M3 18V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z'));
    const label = document.createElement('span');
    label.textContent = title;
    button.append(label);
    if (state.updated) {
      const time = document.createElement('time');
      time.setAttribute('aria-hidden', 'true');
      time.dateTime = state.updated;
      time.textContent = age(state.updated);
      button.append(time);
    }
    node.append(button);
    return node;
  }

  const pinKey = 'qwen-pinned-dialogs';
  const pins = new Set();
  try {
    const saved = JSON.parse(localStorage.getItem(pinKey));
    if (Array.isArray(saved)) saved.forEach(id => pins.add(id));
  } catch { /* Keep the chat list usable if preferences cannot be read. */ }

  function savePins() {
    try { localStorage.setItem(pinKey, JSON.stringify([...pins])); }
    catch { report(new Error('Не удалось сохранить закрепление в браузере.')); }
  }

  function confirmDelete(dialog) {
    const modal = element('delete-chat');
    element('delete-chat-name').textContent = dialog.title;
    modal.returnValue = '';
    modal.onclose = () => {
      modal.onclose = null;
      element('delete-chat-name').textContent = '';
      if (modal.returnValue === 'delete') deleteDialog(dialog);
    };
    modal.showModal();
  }

  function dialogRow(dialog, currentId) {
    const selected = dialog.id === currentId;
    const state = { attribute: 'aria-current', updated: dialog.updated, selected };
    const row = item(dialog.title, date.format(new Date(dialog.updated)), state, () => {
      if (narrow.matches) setCollapsed(true);
      openDialog(dialog.id);
    });
    const pinned = pins.has(dialog.id);
    const pin = document.createElement('button');
    pin.type = 'button';
    pin.className = 'button quiet icon-button pin-dialog';
    pin.disabled = locked;
    pin.title = pinned ? 'Открепить чат' : 'Закрепить чат';
    pin.setAttribute('aria-label', pin.title + ' «' + dialog.title + '»');
    pin.setAttribute('aria-pressed', String(pinned));
    pin.append(navigationIcon('m14 3 7 7-3 1-4 5v4L4 10h4l5-4zM9 15l-6 6'));
    pin.onclick = () => {
      if (pinned) pins.delete(dialog.id);
      else pins.add(dialog.id);
      savePins();
      renderDialogs(dialog.id);
    };
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'button quiet icon-button delete-dialog';
    remove.title = 'Удалить чат';
    remove.setAttribute('aria-label', 'Удалить чат «' + dialog.title + '»');
    remove.disabled = locked;
    remove.append(navigationIcon('M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7'));
    remove.onclick = () => confirmDelete(dialog);
    row.append(pin, remove);
    return row;
  }

  function renderDialogs(focusPin) {
    const query = searchInput.value.trim();
    const { dialogs, projectId, dialogId } = view;
    const scoped = projectId ? dialogs.filter(dialog => dialog.project_id === projectId) : dialogs;
    const visible = [...(query ? matches ?? [] : scoped)];
    visible.sort((a, b) => Number(pins.has(b.id)) - Number(pins.has(a.id)));
    const list = element('dialog-list');
    list.replaceChildren(...visible.map(dialog => dialogRow(dialog, dialogId)));
    if (focusPin !== undefined) {
      const index = visible.findIndex(dialog => dialog.id === focusPin);
      list.children[index]?.querySelector('.pin-dialog').focus();
    }
    const status = element('no-dialogs');
    status.hidden = Boolean(visible.length);
    status.textContent = !query ? 'Здесь появятся диалоги.'
      : matches === null ? 'Ищу по сообщениям…' : 'Ничего не найдено.';
  }

  function search() {
    clearTimeout(searchTimer);
    const version = ++searchVersion;
    const query = searchInput.value.trim();
    matches = null;
    renderDialogs();
    if (!query) return;
    const params = new URLSearchParams({ q: query });
    if (view.projectId) params.set('project', view.projectId);
    searchTimer = setTimeout(async () => {
      try {
        const result = await api('/api/dialogs/search?' + params);
        if (version !== searchVersion) return;
        matches = result;
        renderDialogs();
      } catch (error) {
        if (version !== searchVersion) return;
        element('no-dialogs').textContent = 'Поиск не удался.';
        report(error);
      }
    }, SEARCH_DELAY_MS);
  }

  function setSearch(open) {
    searchInput.hidden = !open;
    searchToggle.setAttribute('aria-expanded', String(open));
    if (open) {
      setCollapsed(false);
      searchInput.focus();
    } else {
      searchInput.value = '';
      search();
      searchToggle.focus();
    }
  }

  const preference = 'qwen-nav-collapsed';
  function restoreNav() {
    setCollapsed(narrow.matches || localStorage.getItem(preference) === 'true');
  }
  restoreNav();
  narrow.addEventListener('change', restoreNav);
  toggle.onclick = () => {
    setCollapsed(!nav.hidden);
    if (!narrow.matches) localStorage.setItem(preference, String(nav.hidden));
    if (narrow.matches && !nav.hidden) element('collapse-nav').focus();
  };
  element('collapse-nav').onclick = toggle.onclick;
  element('nav-shade').onclick = () => setCollapsed(true);
  element('clear').addEventListener('click', () => {
    if (!searchInput.hidden) setSearch(false);
    if (narrow.matches) setCollapsed(true);
  });
  searchToggle.onclick = () => setSearch(searchInput.hidden);
  searchInput.oninput = search;
  searchInput.onkeydown = event => {
    if (event.key === 'Escape') {
      event.preventDefault();
      setSearch(false);
    }
  };
  document.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.code === 'KeyK' &&
        !event.defaultPrevented && !root.hidden && !locked && !document.querySelector('dialog[open]')) {
      event.preventDefault();
      setSearch(true);
      searchInput.select();
    }
  });
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || event.defaultPrevented || document.querySelector('dialog[open]')) return;
    if (nav.hidden) return;
    if (!form.hidden) setProjectForm(false);
    else if (!searchInput.hidden) setSearch(false);
    else if (narrow.matches && !nav.hidden) setCollapsed(true);
    else return;
    event.preventDefault();
  });
  projectToggle.onclick = () => setProjectForm(form.hidden);
  form.onsubmit = async event => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    try {
      await createProject(projectName.value.trim());
      projectName.value = '';
      setProjectForm(false);
    } catch (error) {
      report(error);
    }
  };

  return {
    render({ projects, dialogs, projectId, dialogId }) {
      const scopeChanged = view.projectId !== projectId;
      view = { dialogs, projectId, dialogId };
      const projectRows = [{ id: null, name: 'Все чаты' }, ...projects];
      element('project-list').replaceChildren(...projectRows.map(project => item(
        project.name, null, { attribute: 'aria-pressed', selected: project.id === projectId },
        () => selectProject(project.id),
      )));
      if (scopeChanged && searchInput.value.trim()) search();
      else renderDialogs();
    },
    forget(id) {
      if (pins.delete(id)) savePins();
      if (searchInput.value.trim()) search();
    },
    setDisabled(disabled) {
      if (locked === disabled) return;
      locked = disabled;
      for (const control of nav.querySelectorAll('#clear, .nav-scroll button, .nav-scroll input, #toggle-chat-search')) control.disabled = disabled;
    },
  };
}
