import { api } from './api.js';
import { number } from './bench.js';

const el = id => document.getElementById(id);
const actions = {
  mcp_list: 'Каталог MCP', mcp_call: 'Вызов MCP',
  web_browser: 'Просмотр сайта', web_search: 'Поиск в DuckDuckGo', web_read: 'Чтение источника', web_image: 'Просмотр иллюстрации',
  start_plan: 'Составляет план', complete_step: 'Отмечает шаг', list_files: 'Список файлов',
  read_file: 'Чтение файла', write_file: 'Запись файла', edit_file: 'Правка файла', browser: 'Проверка страницы',
  open: 'Открытие страницы', click: 'Клик', scroll: 'Прокрутка', fill: 'Ввод текста', screenshot: 'Снимок страницы',
  drag: 'Перетаскивание', motion: 'Проверка движения', crop: 'Фрагмент страницы',
};

export function actionLabel(action) {
  if (action.name === 'stage') {
    const focus = ['', 'Требования', 'Граничные случаи', 'Финальная проверка'];
    return action.review ? action.label + ' · ' + focus[action.review] : action.label;
  }
  const name = actions[action.operation] || actions[action.name] || 'Инструмент';
  const point = action.x != null && action.y != null ? '(' + action.x + ', ' + action.y + ')' : '';
  const gesture = action.gesture || (action.to_x != null ? point + ' → (' + action.to_x + ', ' + action.to_y + ')' : point);
  return [name, action.path, action.cached && 'из памяти', action.selector, gesture, action.delta != null && action.delta + ' px',
    action.screenshot && 'снимок ' + action.width * (action.scale || 1) + ' × ' + action.height * (action.scale || 1),
    action.error, ...(action.warnings || [])]
    .filter(Boolean).join(' · ');
}

let planKey = '';
el('plan-close').onclick = event => {
  event.preventDefault();
  el('task-plan').hidden = true;
  if (planKey) localStorage.setItem(planKey, 'hidden');
};

export function setPlan(steps, { live = false, turn } = {}) {
  const panel = el('task-plan');
  if (turn !== undefined) {
    // Improvements share a turn ID, but each version has its own creation time.
    planKey = turn ? 'qwen-plan-' + turn.id + '-' + turn.created_at : '';
  }
  const done = steps?.filter(step => step.result).length || 0;
  if (turn !== undefined || panel.hidden) panel.open = live;
  panel.hidden = !steps?.length || localStorage.getItem(planKey) === 'hidden';
  if (panel.hidden) return;
  el('plan-count').textContent = done + ' / ' + steps.length;
  panel.style.setProperty('--progress', (100 * done / steps.length) + '%');
  el('plan-current').textContent = live ? steps[done]?.title || '' : '';
  el('plan-steps').replaceChildren(...steps.map((step, index) => {
    const li = document.createElement('li');
    li.dataset.state = step.result ? 'done' : live && index === done ? 'active' : 'waiting';
    const title = document.createElement('span');
    title.textContent = step.title;
    li.append(title);
    li.tabIndex = 0;
    li.title = [step.title, step.result].filter(Boolean).join('\n');
    return li;
  }));
  const current = panel.querySelector('[data-state=active]');
  if (current && panel.open) {
    const list = el('plan-steps');
    list.scrollTop += current.getBoundingClientRect().top - list.getBoundingClientRect().top - 8;
  }
}

export function setupFolders(state, update, remember, handle, resetAccess) {
  const modal = el('folders');
  const project = () => state.projects.find(p => p.id === (state.dialog ? state.dialog.project_id : state.project));
  function draw() {
    const parent = project();
    const local = state.dialog ? state.dialog.folder : state.folder?.folder;
    const path = local ?? parent?.folder;
    el('folder').toggleAttribute('data-linked', Boolean(path));
    el('folder').title = path || 'Рабочая папка';
    el('folder-name').hidden = !path;
    el('folder-name').textContent = path?.split(/[\\/]/).at(-1) ?? '';
    el('folder-name').title = path ?? '';
    el('chat-path').textContent = local === '' ? 'Доступ отключён' : local || (path ? 'Из проекта · ' + path : 'Не подключена');
    el('project-folder').hidden = !parent;
    el('folder-project-title').textContent = parent ? 'Проект «' + parent.name + '»' : '';
    el('project-path').textContent = parent?.folder || 'Не подключена';
    modal.querySelector('[data-op=inherit]').hidden = !parent || local == null;
    modal.querySelector('[data-scope=chat][data-op=remove]').hidden = !path;
    modal.querySelector('[data-scope=project][data-op=remove]').hidden = !parent?.folder;
  }
  el('folder').onclick = el('folder-name').onclick = () => { draw(); modal.showModal(); };
  for (const button of modal.querySelectorAll('[data-op]')) {
    button.onclick = handle(async () => {
      if (state.saving) return;
      const { scope, op } = button.dataset;
      const parent = project();
      state.saving = true;
      update();
      try {
        const result = await api('/api/folder', { scope, action: op,
          id: scope === 'project' ? parent.id : state.dialog?.id, revision: state.dialog?.revision });
        if (result.cancelled) return;
        if (scope === 'project') {
          parent.folder = result.folder;
          if (state.dialog) {
            const { turns, ...summary } = await api('/api/dialogs/' + state.dialog.id);
            remember(summary);
          }
        } else if (state.dialog) remember(result);
        else state.folder = result;
        draw();
        resetAccess();
      } finally {
        state.saving = false;
        update();
      }
    });
  }
  return draw;
}

export function duration(ms) {
  if (ms < 1000) return ms < 100 ? '<0,1 с' : number(ms / 1000, 1) + ' с';
  const seconds = Math.floor(ms / 1000);
  return (seconds >= 60 ? Math.floor(seconds / 60) + ' мин ' : '') + seconds % 60 + ' с';
}

export function liveStats(state, clock, activity) {
  const progress = state.progress;
  const sample = state.live;
  const generated = Math.max(sample?.generated || 0, clock.chunks);
  const used = (progress?.total ?? sample?.prompt_tokens);
  const cache = progress?.cache ?? sample?.reused;
  const thinking = clock.thinking + (clock.since ? performance.now() - clock.since : 0);
  const fields = ['всего ' + duration(performance.now() - clock.start)];
  const reasoning = clock.reasoning + (clock.since ? generated - clock.chunks : 0);
  if (thinking || reasoning) fields.push('рассуждения ' + duration(thinking) + ' · ≈' + number(reasoning) + ' ток.');
  if (Number.isFinite(cache)) fields.push('кэш ' + number(cache));
  if (state.capacity && used != null) fields.push('окно ≈' + number((used + generated) * 100 / state.capacity, 1) + '%');
  activity.stats.textContent = fields.join(' · ');
  if (progress) progress.generated = generated;
}

function configurePlanSize() {
  const panel = el('task-plan'), handle = el('plan-grip'), list = el('plan-steps');
  const key = 'qwen-plan-size';
  function size(w,h) {
    panel.style.setProperty('--plan-width', Math.max(220,Math.min(w,panel.parentElement.clientWidth-16))+'px');
    panel.style.setProperty('--plan-height', Math.max(52,Math.min(h,innerHeight*.45))+'px');
  }
  function save() {
    localStorage.setItem(key,[panel.offsetWidth,list.offsetHeight].join(','));
  }
  function reset() {
    localStorage.removeItem(key);
    for (const prop of ['--plan-width','--plan-height']) panel.style.removeProperty(prop);
  }
  const dims = localStorage.getItem(key)?.split(',').map(Number);
  if (dims?.length === 2 && dims.every(Number.isFinite)) {
    panel.style.setProperty('--plan-width',dims[0]+'px');
    panel.style.setProperty('--plan-height',dims[1]+'px');
  }
  let start;
  handle.onpointerdown = event => {
    if (event.button !== 0 || !event.isPrimary) return;
    handle.setPointerCapture(event.pointerId);
    start = {x:event.clientX,y:event.clientY,w:panel.offsetWidth,h:list.offsetHeight,
      factor:getComputedStyle(panel).position === 'absolute' ? -1 : 2};
  };
  handle.onpointermove = event => {
    if (handle.hasPointerCapture(event.pointerId))
      size(start.w + (event.clientX-start.x)*start.factor, start.h + event.clientY-start.y);
  };
  handle.onlostpointercapture = save;
  handle.ondblclick = reset;
  handle.onkeydown = event => {
    if (event.key === 'Home') return reset();
    const delta = {ArrowLeft:[-24,0],ArrowRight:[24,0],ArrowDown:[0,24],ArrowUp:[0,-24]}[event.key];
    if (!delta) return;
    event.preventDefault();
    size(panel.offsetWidth + delta[0],list.offsetHeight + delta[1]);
    save();
  };
}
configurePlanSize();
