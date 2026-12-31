import { format } from './bench.js';
import { duration } from './agent.js';

const ACTIVE_PHASES = new Set(['pending', 'reading', 'thinking', 'writing', 'continuing', 'improving', 'searching', 'tool', 'compact']);

function disclosure() {
  const panel = document.createElement('details');
  panel.className = 'work-activity';
  const summary = document.createElement('summary');
  summary.onclick = event => {
    // Preserve the visible header when folding thousands of lines above the cursor.
    if (!panel.open) return;
    event.preventDefault();
    const messages = panel.closest('.messages');
    const top = summary.getBoundingClientRect().top;
    panel.open = false;
    if (messages) messages.scrollTop += summary.getBoundingClientRect().top - top;
  };
  const fold = document.createElement('span');
  fold.className = 'work-fold';
  fold.textContent = 'Свернуть';
  panel.append(summary);
  return { panel, summary, fold };
}

export function createActivity(telemetry) {
  const { panel, summary, fold } = disclosure();
  panel.hidden = true;
  const title = document.createElement('span');
  title.setAttribute('role', 'status');
  const stats = document.createElement('span');
  stats.className = 'work-stats';
  stats.title = 'Во время генерации токены оценочные. Кэш уже включён во вход.';
  const log = document.createElement('div');
  log.className = 'work-log';
  log.hidden = true;
  const browser = document.createElement('span');
  browser.className = 'work-browser';
  browser.hidden = true;
  summary.append(title, browser, stats, fold);
  const body = document.createElement('div');
  body.className = 'work-body';
  const steps = document.createElement('ol');
  steps.className = 'work-steps';
  steps.hidden = true;
  body.append(steps, log, telemetry);
  panel.append(body);
  return { panel, title, browser, steps, telemetry, stats, log, phase: '', label: '', elapsed: null };
}

export function browserStatus(activity, actions, testing = false) {
  const calls = actions.filter(a => ['browser','web_browser'].includes(a.name));
  const shots = calls.filter(a => a.screenshot).length;
  const errors = calls.filter(a => a.error || a.warnings?.length).length;
  const status = activity.browser;
  status.hidden = !testing && !calls.length;
  status.toggleAttribute('data-warning', !!errors || !calls.length);
  status.title = calls.length ? 'Раскройте ход работы, чтобы посмотреть журнал вызовов' : '';
  status.textContent = !calls.length ? 'Вызовов браузера нет'
    : ['Браузер · вызовов ' + calls.length, shots && 'снимков ' + shots, errors && 'с ошибками ' + errors]
      .filter(Boolean).join(' · ');
}

function renderActivity(activity) {
  const running = ACTIVE_PHASES.has(activity.phase);
  activity.panel.dataset.running = String(running);
  activity.panel.hidden = !running && activity.steps.hidden && !activity.legacy && activity.telemetry.hidden;
  const title = running ? activity.label
    : activity.elapsed === null ? 'Ход работы' : 'Работа заняла ' + (activity.elapsed >= 60000
      ? duration(activity.elapsed) : format(activity.elapsed, 'с', 1000));
  if (activity.title.textContent !== title) activity.title.textContent = title;
}

export function recordActivity(activity, phase, label) {
  const running = ACTIVE_PHASES.has(phase);
  if (running) {
    if (activity.phase !== phase) {
      const step = document.createElement('li');
      activity.steps.append(step);
      activity.steps.hidden = false;
    }
    activity.steps.lastElementChild.textContent = label;
  }
  activity.phase = phase;
  activity.label = label;
  renderActivity(activity);
  return running;
}

export function legacyReasoning(activity, text) {
  activity.legacy?.remove();
  activity.legacy = null;
  if (text) {
    const pre = document.createElement('pre');
    pre.className = 'work-reasoning';
    pre.textContent = text;
    activity.telemetry.before(pre);
    activity.legacy = pre;
  }
  renderActivity(activity);
}

export function appendReasoning(reply, text) {
  const activity = reply.activity;
  if (!reply.thought) {
    if (!activity.legacy) legacyReasoning(activity, text);
    else activity.legacy.append(document.createTextNode('\n\n' + text));
    reply.thought = activity.legacy.lastChild;
  } else reply.thought.appendData(text);
}

export function endReasoning(reply) {
  reply.thought = null;
}

export function setActivityDuration(activity, elapsed) {
  activity.elapsed = elapsed;
  renderActivity(activity);
}
