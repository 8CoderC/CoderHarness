import { api } from './api.js';
const el = id => document.getElementById(id);
export function setupAccess(state, update, report) {
  const button = el('access');
  const modal = el('access-options');
  const form = modal.querySelector('form');
  const approval = el('approval');
  const webAuto = el('web-auto');
  function syncWebOption() {
    el('web-auto-option').hidden = ['read', 'full'].includes(form.elements.access.value);
  }
  form.onchange = syncWebOption;
  const names = Object.fromEntries([...form.elements.access].map(r => [r.value, r.nextElementSibling.firstChild.data]));
  function scope() {
    const parent = state.projects.find(p => p.id === (state.dialog ? state.dialog.project_id : state.project));
    return (state.dialog ? state.dialog.folder : state.folder?.folder) ?? parent?.folder ?? '';
  }
  function key() {
    return 'qwen-access-' + state.dialog.id + '-' + scope();
  }
  function set(mode, automatic, save = true) {
    state.access = Object.hasOwn(names, mode) ? mode : 'ask';
    state.webAuto = Boolean(automatic && ['ask', 'auto'].includes(state.access));
    button.querySelector('span').textContent = names[state.access];
    button.title = 'Режим доступа · ' + names[state.access];
    button.setAttribute('aria-label', button.title);
    button.dataset.mode = state.access;
    if (save && state.dialog) {
      sessionStorage.setItem(key(), state.access);
      sessionStorage.setItem(key() + ':web', String(state.webAuto));
    }
  }
  button.onclick = () => {
    el('access-scope').textContent = scope() || 'Папка не подключена. Доступ к файлам закрыт.';
    form.elements.access.value = state.access;
    webAuto.checked = state.webAuto;
    syncWebOption();
    modal.showModal();
  };
  el('access-cancel').onclick = () => modal.close();
  const resolved = new Set();
  async function apply(mode, automatic) {
    const token = state.control, dialog = state.dialog?.id;
    if (state.flight) {
      if (!token) throw Error('Смена режима сейчас недоступна.');
      const result = await api('/api/run-control', {token, mode, web_auto:automatic});
      if (result.resolved) {
        resolved.add(result.resolved);
        if (pending === result.resolved) {
          pending = null;
          approval.close();
        }
      }
    }
    if (dialog !== state.dialog?.id || (state.control && token !== state.control)) return;
    set(mode, automatic);
    update();
  }
  form.onsubmit = event => {
    event.preventDefault();
    apply(form.elements.access.value, webAuto.checked).then(() => modal.close()).catch(report);
  };
  el('allow-full').onclick = () => apply('full', false).catch(report);

  let pending;
  async function decide(allow) {
    const token = pending;
    if (!token) return;
    pending = null;
    approval.close();
    try {
      await api('/api/approval', { token, allow });
    } catch (error) {
      report(error);
      // A simultaneous access change may already have resolved this request.
    }
  }
  el('allow').onclick = () => decide(true);
  el('deny').onclick = () => decide(false);
  approval.onclose = () => { if (!approval.open) decide(false); };
  return {
    restore() { set(state.dialog && sessionStorage.getItem(key()),
      state.dialog && sessionStorage.getItem(key() + ':web') === 'true', false); },
    save() { set(state.access, state.webAuto); },
    finish() { resolved.clear(); pending = null; approval.close(); el('approval-details').replaceChildren(); },
    ask(request) {
      if (resolved.has(request.token)) return;
      pending = request.token;
      el('allow-full').hidden = !state.control || request.name === 'mcp_call';
      const titles = { web_browser:'Разрешить действие на сайте?', browser: 'Открыть страницу в изолированном браузере?', search: 'Отправить запрос?',
        web_read: 'Загрузить текст страницы?', web_image: 'Загрузить изображение для Qwen?',
        edit_file: 'Заменить фрагмент?', write_file: request.exists ? 'Перезаписать файл целиком?' : 'Создать файл?' };
      el('approval-title').textContent = request.name === 'mcp_call' ? 'Вызвать внешний инструмент MCP?' : titles[request.name];
      el('approval-path').textContent = request.path;
      const details = el('approval-details');
      details.replaceChildren();
      function add(label, text) {
        const pre = document.createElement('pre');
        pre.textContent = text || 'Пустой текст';
        details.append(label, pre);
      }
      if (request.name === 'edit_file') add('Сейчас', request.old);
      if (request.name === 'mcp_call') add('Сервер получит эти аргументы и сможет выполнить действие со своими правами.', request.content);
      else if (request.name !== 'browser' || request.content) add(request.name === 'search' ? 'Запрос' :
        request.name === 'browser' ? 'HTML' : request.name === 'web_browser' ? 'Действие' : request.name.startsWith('web_') ? 'Адрес' : 'Будет записано', request.content);
      approval.showModal();
    },
  };
}
