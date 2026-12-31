import { format, number } from './bench.js';
import { browserStatus, createActivity, legacyReasoning, recordActivity, setActivityDuration } from './chat-activity.js';
import { makeCopyButton, renderMarkdown } from './reply-format.js';
import { createStreamingReply } from './reply-stream.js';
import { attachPreview } from './html-preview.js';
import { actionLabel, duration } from './agent.js';
import { renderChanges } from './file-changes.js';
import { showTool, viewImage } from './tool-feed.js';

export const element = id => document.getElementById(id);
const messages = element('messages');
const messageList = element('message-list');
const jump = element('jump-to-latest');
const BOTTOM_MARGIN = 4;
let followingLatest = true;
let lastAutoScroll = null;

function updateScrollControls() {
  followingLatest = messages.scrollHeight - messages.scrollTop - messages.clientHeight <= BOTTOM_MARGIN;
  lastAutoScroll = followingLatest ? messages.scrollTop : null;
  jump.hidden = followingLatest;
}

export function scrollToLatest(force = false) {
  if (force) followingLatest = true;
  if (!followingLatest) return;
  // A smooth scroll targets an obsolete height as soon as the next chunk arrives.
  messages.scrollTo({ top: messages.scrollHeight, behavior: 'instant' });
  lastAutoScroll = messages.scrollTop;
  jump.hidden = true;
}

messages.addEventListener('scroll', () => {
  // A streamed chunk or a decoded attachment can change scrollHeight before our own scroll event.
  if (followingLatest && messages.scrollTop === lastAutoScroll) return;
  updateScrollControls();
}, { passive: true });
const resize = new ResizeObserver(() => {
  if (!messages.clientHeight || !element('empty').hidden) return;
  if (followingLatest) scrollToLatest();
  else updateScrollControls(); // A fold or viewport resize may reach the end without a scroll event.
});
resize.observe(messages);
resize.observe(messageList);
// Opening an older disclosure is a reading action. Keep its header in view.
messageList.addEventListener('click', event => {
  if (!event.target.closest('summary, .code-fold')) return;
  followingLatest = false;
  requestAnimationFrame(updateScrollControls);
});
jump.onclick = () => {
  scrollToLatest(true);
  messages.focus({ preventScroll: true });
};
// The floating control is a sibling of the scroll container.
jump.addEventListener('wheel', event => {
  if (event.ctrlKey || !event.deltaY) return;
  event.preventDefault();
  const unit = event.deltaMode === 1 ? parseFloat(getComputedStyle(messages).lineHeight)
    : event.deltaMode === 2 ? messages.clientHeight : 1;
  messages.scrollBy({ top: event.deltaY * unit, behavior:'instant' });
}, { passive:false });

function message(kind, role, text) {
  element('empty').hidden = true;
  const block = document.createElement('article');
  block.classList.add('message', 'message-' + kind);
  const title = document.createElement('h3');
  if (kind === 'user') title.className = 'sr-only';
  title.textContent = role;
  const content = document.createElement(kind === 'user' ? 'pre' : 'div');
  content.textContent = text;
  block.append(title, content);
  messageList.append(block);
  return { block, content };
}

export function showUser(text, attachments, dialogId) {
  const { block } = message('user', 'Вы', text);
  if (!attachments.length) return;
  const files = document.createElement('p');
  files.className = 'attachment-name';
  for (const file of attachments) {
    const link = document.createElement('a');
    link.href = '/api/dialogs/' + dialogId + '/attachments/' + file.id;
    link.textContent = file.name;
    if (file.kind === 'image') {
      const img = document.createElement('img');
      img.alt = file.name;
      img.loading = 'lazy';
      img.src = link.href + '?preview';
      link.className = 'sent-image';
      link.title = 'Открыть изображение · ' + file.name;
      link.replaceChildren(img);
      link.onclick = event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        viewImage(img.src, file.name, link.href);
      };
      img.onerror = () => {
        link.textContent = file.name;
        link.className = '';
        link.onclick = null;
      };
    }
    files.append(link);
  }
  block.append(files);
}

export function showReply(onContinue) {
  const { block, content } = message('assistant', 'Qwen', '');
  content.className = 'answer-content';
  const outcome = document.createElement('div');
  outcome.className = 'message-outcome';
  outcome.hidden = true;
  const label = document.createElement('p');
  label.setAttribute('role', 'status');
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'button secondary';
  button.textContent = 'Продолжить';
  button.hidden = true;
  button.onclick = onContinue;
  outcome.append(label, button);
  const telemetry = document.createElement('dl');
  telemetry.className = 'reply-telemetry';
  telemetry.hidden = true;
  const activity = createActivity(telemetry);
  const actions = document.createElement('div');
  actions.className = 'reply-actions';
  const sources = document.createElement('details');
  sources.className = 'reply-sources';
  sources.hidden = true;
  const reply = { block, content, outcome, label, button, activity, telemetry, actions, sources, text: '' };
  const skills = document.createElement('p');
  skills.className = 'reply-skills';
  skills.hidden = true;
  content.before(skills);
  reply.showSkills = keys => {
    skills.hidden = !keys.length;
    skills.textContent = 'Навыки · ' + keys.join(' · ');
  };
  reply.copy = makeCopyButton('Копировать ответ', () => reply.copyText ?? reply.text);
  reply.copy.classList.add('reply-copy');
  reply.copy.hidden = true;
  content.before(activity.panel);
  actions.append(reply.copy);
  reply.changes = document.createElement('div');
  reply.changes.hidden = true;
  block.append(outcome, sources, reply.changes, actions);
  return reply;
}

function action(label, icon, click, text = '') {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'button quiet';
  button.setAttribute('aria-label', label);
  button.title = label;
  button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${icon}"/></svg>`;
  if (text) button.append(text);
  button.onclick = click;
  return button;
}

export function addUpdate(reply, text) {
  const item = document.createElement('div');
  item.className = 'answer-content tool-update';
  renderMarkdown(item, text);
  reply.activity.panel.before(item);
  if (reply.pendingTool) item.after(reply.pendingTool);
}

export function renderTimeline(reply, turn) {
  reply.block.querySelectorAll(':scope > :is(.tool-update,.tool-entry,.tool-group)').forEach(item => item.remove());
  reply.thought = null;
  reply.pendingTool = null;
  const segments = replySegments(turn);
  reply.showSkills([...new Set(segments.flatMap(s => s.skills || []))]);
  legacyReasoning(reply.activity, turn.reasoning || '');
  for (const segment of segments) {
    const updates = segment.updates ?? [];
    const items = [];
    let index = 0;
    for (const action of segment.actions ?? []) {
      while (index < updates.length && index < (action.after_updates ?? updates.length)) items.push(updates[index++]);
      items.push(action);
    }
    items.push(...updates.slice(index));
    for (const item of items) {
      if (typeof item === 'string') addUpdate(reply, item);
      else {
        const change = segment.changes?.find(file => file.path === item.path?.replaceAll('\\','/'));
        showTool(reply, item, false, change);
      }
    }
  }
}

export function renderActions(reply, turn, improve, selectVersion) {
  const { version, version_count: count } = turn;
  reply.block.dataset.turn = turn.id;
  reply.block.querySelector(':scope > .reply-archive')?.remove();
  if (turn.archives?.length) {
    const history = document.createElement('div');
    history.className = 'reply-archive';
    for (const archived of turn.archives) {
      const detail = document.createElement('details');
      detail.open = true;
      const label = document.createElement('summary');
      label.textContent = 'Ответ Qwen · версия ' + archived.version;
      const content = document.createElement('div');
      content.className = 'answer-content';
      renderMarkdown(content, archived.answer);
      detail.append(label, content);
      if (archived.changes?.length) {
        const files = document.createElement('div');
        renderChanges(files, archived.changes);
        detail.append(files);
      }
      history.append(detail);
    }
    const selected = document.createElement('strong');
    selected.textContent = 'Выбрана версия ' + version + ' из ' + count;
    history.append(selected);
    reply.activity.panel.before(history);
  }
  reply.actions.replaceChildren(reply.copy);
  if (turn.answer?.trim() && ['finished', 'length'].includes(turn.status)) {
    const button = action('Улучшить ответ', 'M4 17 16 5l3 3L7 20H4zM13 8l3 3M6 3v6M3 6h6m10 8v6m-3-3h6',
      () => improve(turn, reply), 'Улучшить');
    button.classList.add('improve');
    button.title = 'Переписать выбранный ответ и сохранить новую версию';
    reply.actions.append(button);
  }
  if (count > 1) {
    const picker = document.createElement('div');
    picker.className = 'version-picker';
    const previous = action('Предыдущая версия', 'm15 6-6 6 6 6', () => selectVersion(turn.id, version - 1));
    const next = action('Следующая версия', 'm9 6 6 6-6 6', () => selectVersion(turn.id, version + 1));
    previous.dataset.boundary = String(version === 1);
    next.dataset.boundary = String(version === count);
    const label = document.createElement('span');
    label.textContent = version + ' / ' + count;
    const parent = replySegments(turn)[0]?.improved_from;
    label.title = parent ? 'Улучшение версии ' + parent : 'Исходный ответ';
    label.setAttribute('aria-label', 'Версия ' + version + ' из ' + count + '. ' + label.title);
    picker.append(previous, label, next);
    reply.actions.append(picker);
  }
  showSources(reply, replySegments(turn)[0]?.web_search);
  attachPreview(reply, turn);
}

export function showSources(reply, search) {
  const panel = reply.sources;
  panel.hidden = !search;
  if (!search) return;
  const summary = document.createElement('summary');
  const query = search.query ? ' · ' + search.query : '';
  const title = search.reused ? 'Сохранённые источники' : 'Источники';
  summary.textContent = (search.error || title + ' (' + search.results.length + ')') + query;
  panel.toggleAttribute('data-error', Boolean(search.error));
  panel.replaceChildren(summary);
  const list = document.createElement('ol');
  for (const item of search.results) {
    if (!/^https?:\/\//i.test(item.url)) continue;
    const row = document.createElement('li');
    const link = document.createElement('a');
    link.href = item.url;
    link.rel = 'noopener noreferrer';
    link.target = '_blank';
    link.textContent = item.title;
    const snippet = document.createElement('p');
    snippet.textContent = [item.opened && 'Страница открыта', item.viewed && 'Изображений просмотрено ' + item.viewed,
      item.snippet].filter(Boolean).join(' · ');
    row.append(link, snippet);
    list.append(row);
  }
  if (list.childElementCount) panel.append(list);
}

export function showAnswer(reply, text, { streaming = false, empty = '' } = {}) {
  reply.stream?.dispose();
  reply.stream = null;
  reply.text = text;
  reply.copyText = null;
  reply.copy.hidden = streaming || !text;
  if (streaming) {
    reply.content.replaceChildren();
    reply.stream = createStreamingReply(reply.content);
    if (text) reply.stream.append(text);
  } else if (!text) reply.content.textContent = empty;
  else {
    renderMarkdown(reply.content, text);
    // A single code block is the deliverable. Mixed replies retain their Markdown.
    const onlyCode = reply.content.querySelector(':scope > .code-frame:only-child pre > code');
    if (onlyCode) reply.copyText = onlyCode.textContent;
  }
}

export function appendAnswer(reply, text) {
  if (!reply.stream) showAnswer(reply, reply.text, { streaming: true });
  reply.text += text;
  reply.stream.append(text);
}

const OUTCOMES = {
  pending: 'Ожидание модели…',
  reading: 'Читает контекст…',
  thinking: 'Рассуждает…',
  writing: 'Пишет ответ…',
  finished: 'Ответ завершён.',
  length: 'Достигнут лимит ответа.',
  stopped: 'Генерация остановлена.',
  failed: 'Генерация прервана из-за ошибки.',
  continuing: 'Qwen продолжает ответ…',
  improving: 'Qwen улучшает ответ…',
  searching: 'Готовит поисковый запрос…',
};

export function showOutcome(reply, kind, resumable = false, notice = null, progress = null) {
  const label = notice === 'stopped' ? 'Продолжение остановлено.'
    : notice === 'failed' ? 'Продолжение прервано из-за ошибки.'
    : kind === 'searching' && progress?.query ? 'Ищет в DuckDuckGo · ' + progress.query
    : kind === 'reading' && progress ? 'Читает контекст · ' + number(progress.processed) + ' / ' + number(progress.total)
    : kind === 'tool' || kind === 'compact' ? progress : OUTCOMES[kind];
  const running = recordActivity(reply.activity, kind, label);
  reply.outcome.hidden = running || kind === 'finished';
  reply.outcome.dataset.kind = notice || kind;
  reply.label.textContent = label;
  reply.button.hidden = !resumable;
}

export function renderContext(capacity, metrics, progress) {
  const limit = capacity ?? metrics?.context_limit;
  const used = progress ? progress.total + (progress.generated || 0) : metrics?.context_used ?? (Number.isFinite(metrics?.input_tokens)
    ? metrics.input_tokens + (metrics.output_tokens ?? 0) : null);
  const bar = element('context-bar');
  const fill = used != null && limit ? Math.min(100, Math.round(100 * used / limit)) : null;
  element('context-summary').textContent = fill == null ? (limit ? 'Окно ' + number(limit) : 'Контекст') : 'Контекст ' + fill + '%';
  element('context-toggle').style.setProperty('--fill', (fill ?? 0) + '%');
  bar.max = limit ?? 1;
  bar.value = used ?? 0;
  element('context-usage').textContent = number(used) + ' / ' + number(limit);
  element('context-caption').textContent = progress ? 'Текущий вход и оценка выхода'
    : used == null ? (limit ? 'Пока без замера' : 'Размер окна появится после подключения.')
    : !Number.isFinite(metrics?.output_tokens) ? 'Последний замер · только вход'
    : (metrics?.context_limit && capacity && metrics.context_limit !== capacity
      ? 'Последний замер · другой профиль' : 'Последний запрос · вход и выход');
}

const replyDate = new Intl.DateTimeFormat('ru', {
  dateStyle: 'short', timeStyle: 'medium',
});

function sumMetric(segments, key) {
  if (!segments.length || segments.some(segment => !Number.isFinite(segment[key]))) return null;
  return segments.reduce((sum, segment) => sum + segment[key], 0);
}

export function renderReplyTelemetry(reply, turn) {
  const segments = turn.segments ?? (turn.metrics ? [turn.metrics] : []);
  renderChanges(reply.changes, segments.flatMap(s => s.changes || []));
  reply.block.querySelector('.check-warning')?.remove();
  const lastSegment = segments.at(-1);
  if (lastSegment?.unverified || lastSegment?.review_pass < lastSegment?.review_total) {
    const warning = document.createElement('div');
    warning.className = 'check-warning';
    warning.textContent = lastSegment.unverified ? 'Проверка не завершена. ' + lastSegment.unverified
      : 'Режим ×3 прерван. Начато проходов ' + lastSegment.review_pass + ' из 3.';
    reply.content.before(warning);
  }
  const elapsed = sumMetric(segments, 'elapsed_ms');
  const calls = segments.flatMap(s => s.requests || [s]);
  const inputs = calls.map(segment => number(segment.input_tokens)).join(' · ');
  const fields = [
    ['Создан', turn.created_at ? replyDate.format(new Date(turn.created_at)) : '—'],
    ['Длительность', format(elapsed, 'с', 1000)],
    [calls.length > 1 ? 'Вход, по запросам' : 'Вход', inputs || '—'],
    ['Выход', number(sumMetric(segments, 'output_tokens'))],
  ];
  const reasoning = sumMetric(segments, 'reasoning_tokens');
  if (reasoning > 0) fields.push(['Рассуждения', number(reasoning)]);
  const thinking = sumMetric(segments, 'reasoning_ms');
  const cached = sumMetric(segments, 'cached_tokens');
  if (cached != null) fields.push(['Из кэша', number(cached)]);
  const stats = [];
  if (thinking) stats.push('рассуждал ' + duration(thinking));
  if (reasoning) stats.push(number(reasoning) + ' ток. на рассуждения');
  if (cached != null) stats.push('кэш ' + number(cached) + (calls.length > 1 ? ' суммарно' : ''));
  const last = calls.at(-1);
  const capacity = segments.at(-1)?.context_limit;
  if (capacity && last?.input_tokens != null && last.output_tokens != null) {
    stats.push('окно ' + number((last.input_tokens + last.output_tokens) * 100 / capacity, 1) + '%');
  }
  const log = [];
  const testing = segments.some(s => s.testing) ||
    (segments.some(s => s.actions) && /тестир|покрути|проверь.{0,30}(сцен|страниц|html)/i.test(turn.prompt || ''));
  browserStatus(reply.activity, segments.flatMap(s => s.actions || []), testing);
  for (const segment of segments) {
    if (segment.compaction) {
      log.push('Контекст сжат · пар сообщений ' + segment.compaction.turns + (segment.compaction.media ? ' · вложения остались в истории' : ''));
      stats.push('контекст сжат');
    }
    for (const action of segment.actions ?? []) log.push(actionLabel(action));
    if (segment.plan?.length) log.push('План Qwen');
    for (const step of segment.plan ?? []) log.push((step.result ? '✓ ' : '○ ') + step.title + (step.result ? ' — ' + step.result : ''));
    for (const request of segment.requests ?? []) {
      if (request.recovery) log.push(request.recovery);
    }
  }
  reply.activity.stats.textContent = stats.join(' · ');
  reply.activity.log.textContent = log.join('\n');
  reply.activity.log.hidden = !log.length;
  reply.activity.steps.hidden = true;
  reply.telemetry.replaceChildren(...fields.map(([label, value]) => {
    const item = document.createElement('div');
    const title = document.createElement('dt');
    title.textContent = label;
    const detail = document.createElement('dd');
    detail.textContent = value;
    item.append(title, detail);
    return item;
  }));
  reply.telemetry.hidden = false;
  setActivityDuration(reply.activity, elapsed);
}

export function clearMessages() {
  followingLatest = true;
  lastAutoScroll = null;
  jump.hidden = true;
  messages.querySelectorAll('.message').forEach(block => block.remove());
  element('empty').hidden = false;
}

export function replySegments(turn) {
  return turn?.segments?.length ? turn.segments : turn?.metrics ? [turn.metrics] : [];
}

function knownTotal(segments, key) {
  const values = segments.map(segment => segment[key]).filter(Number.isFinite);
  return values.length ? values.reduce((sum, value) => sum + value, 0) : null;
}

export function renderInference(turn, segments, { active, firstTokenMs, progress, live }) {
  const metrics = turn?.metrics;
  segments = segments.flatMap(s => [s, ...(s.compaction?.requests ?? [])]);
  const { time_ms: elapsed, processed, cache: cached } = live?.prompt_ms > 0
    ? { time_ms: live.prompt_ms, processed: live.prompt_tokens, cache: live.reused ?? progress?.cache }
    : progress ?? {};
  const prefill = elapsed > 0 && Number.isFinite(processed)
    ? Math.max(0, processed - (cached ?? 0)) / (elapsed / 1000) : null;
  const ttft = active ? firstTokenMs : metrics?.ttft_ms;
  const decode = format(active ? live?.tokens_per_s_mean : metrics?.decode_tps, 'ток/с');
  const fields = {
    ttft_ms: Number.isFinite(ttft) && ttft < 1000 ? format(ttft, 'мс') : format(ttft, 'с', 1000),
    decode_tps: !active && metrics?.decode_tps_estimated && decode !== '—' ? '≈ ' + decode : decode,
    prefill_tps: format(active ? prefill : metrics?.prefill_tps, 'ток/с'),
    cached_tokens: number(active ? cached : metrics?.cached_tokens),
  };
  for (const [name, value] of Object.entries(fields)) {
    const field = document.querySelector('[data-metric="' + name + '"]');
    if (field.textContent !== value) field.textContent = value;
  }
  const speed = element('quick-speed');
  speed.hidden = decode === '—';
  speed.textContent = fields.decode_tps;
  const input = knownTotal(segments, 'input_tokens');
  const output = knownTotal(segments, 'output_tokens');
  element('chat-token-total').textContent = input == null && output == null
    ? '—' : `${number(input)} / ${number(output)}`;
  element('chat-cache-total').textContent = number(knownTotal(segments, 'cached_tokens'));
  const caption = element('inference-caption');
  caption.hidden = !active && !metrics;
  caption.textContent = active ? 'Текущий запрос' : 'Последний замер';
}

export function renderReplyFiles(turn) {
  const saved = element('saved');
  saved.replaceChildren();
  saved.hidden = !turn?.run;
  if (!turn?.run) return;
  for (const [name, extension] of [['Ответ', 'txt'], ['Метрики', 'json'], ['HTML', 'html']]) {
    if (extension === 'html' && !turn.html) continue;
    const link = document.createElement('a');
    link.href = '/api/chat-artifacts/' + turn.run + '/answer.' + extension;
    link.textContent = name + ' .' + extension;
    saved.append(link);
  }
}
