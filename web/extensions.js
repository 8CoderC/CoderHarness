import { api } from './api.js';

const el = id => document.getElementById(id);
const modal = el('extensions');
const status = el('ext-status');
const form = el('mcp-editor');
let busy = false;

function node(tag, text, style) {
  const item = document.createElement(tag);
  if (text) item.textContent = text;
  if (style) item.className = style;
  return item;
}

function button(label, click) {
  const item = node('button', label, 'button secondary');
  item.type = 'button';
  item.onclick = click;
  return item;
}

function notice(text = '', error = false) {
  status.textContent = text;
  status.toggleAttribute('data-error', error);
  if (text && modal.open) status.scrollIntoView({block:'nearest'});
}

async function update(payload, success, failed) {
  if (busy) return;
  busy = true;
  const buttons = modal.querySelectorAll('button:not(#close-extensions), select, input, textarea');
  for (const control of buttons) control.disabled = true;
  notice(payload.op === 'connect' ? 'Получаю список инструментов…' : '');
  try {
    const result = await api('/api/extensions', payload);
    if (payload.op === 'view') el('skills-list').replaceChildren(...result.skills.map(skillRow));
    if (payload.op !== 'skill') {
      el('mcp-list').replaceChildren(...result.servers.map(serverRow));
      if (!result.servers.length) {
        el('mcp-list').append(node('p', 'Пока нет подключений', 'ext-empty'));
      }
    }
    success?.(result);
    if (payload.op === 'skill') {
      const select = el('skill-' + payload.id);
      select.disabled = false;
      select.focus({preventScroll:true});
    }
  } catch (error) {
    failed?.();
    notice(error.message, true);
  } finally {
    for (const control of buttons) control.disabled = false;
    busy = false;
  }
}

function skillRow(skill) {
  const row = node('div', '', 'ext-row');
  const details = node('details');
  const summary = node('summary', skill.title);
  summary.append(node('span', skill.hint));
  details.append(summary, node('code', '$' + skill.id), node('p', skill.guide));
  const mode = node('select');
  mode.setAttribute('aria-label', skill.title);
  for (const [value, label] of [['auto','Авто'], ['on','Всегда'], ['off','Выкл.']]) {
    mode.add(new Option(label, value));
  }
  mode.id = 'skill-' + skill.id;
  mode.value = skill.mode;
  mode.onchange = () => {
    const value = mode.value;
    update({op:'skill', id:skill.id, mode:value}, () => {
      skill.mode = value;
      notice('Сохранено. Применится со следующего запроса.');
    }, () => { mode.value = skill.mode; });
  };
  row.append(details, mode);
  return row;
}

function serverRow(server) {
  const {id, enabled, tools, spec} = server;
  const row = node('div', '', 'ext-server');
  const details = node('details');
  const summary = node('summary', id);
  summary.append(node('span', (enabled ? 'Включён' : 'Отключён') + ' · ' + spec.type + ' · инструментов ' + tools.length));
  details.append(summary, node('p', spec.url || spec.command), node('code', tools.join(', ')));
  const actions = node('div', '', 'ext-actions');
  const toggle = button(enabled ? 'Отключить' : 'Включить', () =>
    update({op:'toggle', id, enabled:!enabled}, () => notice(id + (enabled ? ' отключён' : ' включён'))));
  const edit = button('Настроить', () => editor(server));
  const remove = button('Удалить', () => {
    const confirm = button('Да, удалить', () => update({op:'remove', id}, () => notice('Подключение удалено.')));
    confirm.classList.add('ext-danger');
    actions.replaceChildren(node('span','Удалить ' + id + '?'), confirm, button('Отмена', () => {
      actions.replaceChildren(toggle, edit, remove);
      remove.focus();
    }));
    confirm.focus();
  });
  actions.append(toggle, edit, remove);
  row.append(details, actions);
  return row;
}

function transport() {
  const local = el('mcp-type').value === 'stdio';
  el('mcp-http').hidden = el('mcp-http').disabled = local;
  el('mcp-stdio').hidden = el('mcp-stdio').disabled = !local;
}

function editor(server = {}) {
  notice();
  form.hidden = false;
  el('mcp-overview').hidden = true;
  el('mcp-name').readOnly = !!server.id;
  el('mcp-name').value = server.id || '';
  const spec = server.spec ?? {};
  el('mcp-type').value = spec.type || 'http';
  el('mcp-url').value = spec.url || '';
  el('mcp-token').value = spec.token_env || '';
  el('mcp-command').value = spec.command || '';
  el('mcp-args').value = spec.args?.join('\n') || '';
  el('mcp-env').value = spec.env?.join(', ') || '';
  transport();
  el(server.id ? 'mcp-type' : 'mcp-name').focus();
}

function overview() {
  form.hidden = true;
  el('mcp-overview').hidden = false;
  notice();
}

function tab(skills) {
  el('skills-tab').setAttribute('aria-pressed', String(skills));
  el('mcp-tab').setAttribute('aria-pressed', String(!skills));
  el('skills-page').hidden = !skills;
  el('mcp-page').hidden = skills;
  notice();
}

form.onsubmit = event => {
  event.preventDefault();
  const value = id => el('mcp-' + id).value.trim();
  const type = value('type');
  const spec = type === 'http' ? {type, url:value('url'), token_env:value('token')} :
    {type, command:value('command'), args:value('args').split('\n').filter(Boolean),
      env:value('env').split(/[,\s]+/).filter(Boolean)};
  const id = value('name');
  update({op:'connect', id, spec, replace:el('mcp-name').readOnly}, result => {
    overview();
    const server = result.servers.find(item => item.id === id);
    notice('Подключено · ' + id + ' · инструментов ' + server.tools.length);
  });
};

el('add-mcp').onclick = () => editor();
el('mcp-type').onchange = transport;
el('cancel-mcp').onclick = overview;
el('skills-tab').onclick = () => tab(true);
el('mcp-tab').onclick = () => tab(false);
el('close-extensions').onclick = () => modal.close();
el('open-extensions').onclick = () => {
  if (!busy) {
    overview();
    tab(true);
    el('skills-list').replaceChildren(node('p', 'Загрузка…', 'muted'));
    el('mcp-list').replaceChildren();
    update({op:'view'}, null, () => el('skills-list').replaceChildren());
  }
  modal.showModal();
};
