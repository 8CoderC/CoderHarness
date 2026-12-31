import { api, streamChat } from './api.js';
import { appendReasoning, browserStatus, endReasoning } from './chat-activity.js';
import { setupAccess } from './tool-controls.js';
import { showTool } from './tool-feed.js';
import { closeChanges } from './file-changes.js';
import { actionLabel, liveStats, setPlan, setupFolders } from './agent.js';
import { createNavigation } from './chat-navigation.js';
import { createDrafts } from './drafts.js';
import { createComposer } from './composer.js';
import { setupDictation } from './dictation.js';
import { configureTokenLimit } from './token-limit.js';
import { setupPages, closePreview, syncPreviewControls, performAction } from './html-preview.js';
import {
  addUpdate, appendAnswer, clearMessages, element, renderContext, renderInference, renderReplyFiles,
  renderActions, renderReplyTelemetry, replySegments, showSources,
  scrollToLatest, showAnswer, showOutcome, renderTimeline, showReply, showUser,
} from './chat-view.js';

const prompt = element('prompt');
const input = element('file');
const tokenLimit = element('token-limit');
const level = element('reasoning-level');
const webSearch = element('web-search');
const searchQuery = element('search-query');
const searchOptions = element('search-options');
const FILE_LIMIT = 24 * 1024 * 1024;
const MEDIA_TYPES = new Set(input.accept.split(',').filter(type => type.includes('/')));

export function createChat(report, onChange) {
  let searchEnabled = localStorage.getItem('qwen-web-search') !== 'off';
  const state = {
    connected: false, dialog: null, list: [], projects: [], project: null, draftFiles: [],
    flight: null, loading: true, saving: false, last: null, reply: null,
    effort: 'off', capacity: null, usage: null, progress: null,
    earlierSegments: [], live: null, firstTokenMs: null,
  };
  setupPages(state);
  configureTokenLimit(tokenLimit, element('token-half'), element('token-double'));
  const navigation = createNavigation({
    openDialog: handle(openDialog), deleteDialog: handle(deleteDialog), selectProject: handle(selectProject), createProject, report,
  });
  const editor = createComposer(prompt, { onFile: addFile, onInput: update, report });
  const cancelDictation = setupDictation(prompt, report);
  const drafts = createDrafts(prompt, report);
  const access = setupAccess(state, update, report);
  const drawFolder = setupFolders(state, update, rememberDialog, handle, access.restore);
  let previewUrl = null;

  function update() {
    const changing = Boolean(state.flight || state.loading || state.saving);
    const busy = changing || Boolean(state.dialog?.busy);
    const hasMedia = state.draftFiles.some(item => item.kind === 'media');
    const steering = Boolean(state.control);
    element('send').disabled = steering ? state.posting || !prompt.value.trim() :
      busy || !state.connected || (!prompt.value.trim() && !hasMedia);
    element('send').hidden = Boolean(state.flight && (!steering || !prompt.value.trim()));
    element('send').title = steering ? 'Отправить уточнение' : 'Отправить';
    element('send').setAttribute('aria-label', element('send').title);
    prompt.placeholder = steering ? 'Уточнить задачу для следующего шага' : 'Опишите задачу или вставьте код';
    element('stop').hidden = !state.flight;
    level.disabled = busy;
    webSearch.disabled = searchQuery.disabled = busy || state.access === 'read';
    setSearch(searchEnabled && state.access !== 'read');
    element('access').disabled = (busy && !steering) || !state.toolAccess;
    for (const button of document.querySelectorAll('.improve')) button.disabled = busy || !state.connected;
    for (const button of document.querySelectorAll('.version-picker button')) {
      button.disabled = busy || button.dataset.boundary === 'true';
    }
    syncPreviewControls();
    element('attach').disabled = busy;
    element('folder').disabled = element('folder-name').disabled = busy;
    element('download').disabled = !state.last?.answer;
    element('download').hidden = element('download').disabled;
    navigation.setDisabled(changing);
    if (state.reply) state.reply.button.disabled = busy || !state.connected;
    const status = element('dialog-status');
    const text = state.loading ? 'Открываю диалог…' :
      state.dialog?.busy && !state.flight ? 'Жду завершения сохранения…' : '';
    if (status.textContent !== text) status.textContent = text;
    status.hidden = !text;
    onChange();
  }

  function updateInference() {
    renderInference(state.last, [...state.earlierSegments, ...replySegments(state.last)], {
      active: Boolean(state.flight || state.dialog?.busy),
      progress: state.progress,
      live: state.live,
      firstTokenMs: state.firstTokenMs,
    });
  }

  function renderList() {
    drawFolder();
    navigation.render({ projects: state.projects, dialogs: state.list, projectId: state.project, dialogId: state.dialog?.id });
    const name = state.projects.find(project => project.id === (state.dialog ? state.dialog.project_id : state.project));
    element('chat-title').textContent = state.dialog?.title ?? 'Новый чат';
    element('chat-project').hidden = !name;
    element('chat-project').textContent = name?.name ?? '';
  }

  async function deleteDialog(dialog) {
    if (state.flight || state.loading || state.saving) return;
    state.saving = true;
    update();
    try {
      await api('/api/dialogs/' + dialog.id + '/delete', { revision: dialog.revision });
      state.list = state.list.filter(item => item.id !== dialog.id);
      navigation.forget(dialog.id);
      drafts.forget(dialog.id);
      if (state.dialog?.id === dialog.id) {
        state.draftFiles = [];
        await openDialog('');
      } else {
        renderList();
      }
    } finally {
      state.saving = false;
      update();
    }
  }

  async function createProject(name) {
    state.saving = true;
    update();
    try {
      const project = await api('/api/projects', { name });
      state.projects.push(project);
      state.projects.sort((left, right) => left.name.localeCompare(right.name, 'ru'));
      await selectProject(project.id);
    } finally {
      state.saving = false;
      update();
    }
  }

  async function selectProject(id) {
    if (state.project === id) return;
    state.project = id;
    if (!state.dialog || (id && state.dialog.project_id !== id)) await openDialog('');
    else rememberDialog(state.dialog);
  }

  function rememberDialog(summary) {
    state.dialog = summary;
    const url = new URL(location.href);
    if (summary) {
      state.list = [summary, ...state.list.filter(dialog => dialog.id !== summary.id)]
        .sort((left, right) => right.updated.localeCompare(left.updated));
      url.searchParams.set('dialog', summary.id);
    } else {
      url.searchParams.delete('dialog');
    }
    if (state.project) url.searchParams.set('project', state.project);
    else url.searchParams.delete('project');
    history.replaceState(null, '', url);
    renderList();
  }

  function renderDialog(snapshot, anchor = null) {
    closeChanges();
    const { turns, ...summary } = snapshot ?? { turns: [] };
    const existing = anchor && document.querySelector(`[data-turn="${anchor}"]`);
    if (!existing) {
      clearMessages();
      state.reply = null;
    }
    state.historyMedia = turns.some(turn => turn.id > (summary.memory_through ?? 0) &&
      turn.attachments.some(file => file.kind === 'image' || file.kind === 'video'));
    rememberDialog(snapshot ? summary : null);
    state.last = turns.at(-1) ?? null;
    setPlan(replySegments(state.last).findLast(s => s.plan?.length)?.plan, { turn: state.last });
    state.earlierSegments = turns.slice(0, -1).flatMap(replySegments);
    state.effort = summary.effort ?? 'off';
    level.value = state.effort;
    state.usage = turns.findLast(turn => Number.isFinite(turn.metrics?.input_tokens))?.metrics ?? null;
    state.progress = null;
    for (const turn of turns) {
      if (existing && turn.id !== anchor) continue;
      if (!existing) showUser(turn.prompt, turn.attachments, summary.id);
      const last = turn === state.last;
      const empty = turn.status === 'finished' || (turn.status === 'length' && !turn.reasoning) ? 'Ответ пуст.' : '';
      const reply = showReply(continueReply);
      if (existing) {
        existing.replaceWith(reply.block);
        reply.block.classList.add('version-change');
      }
      showAnswer(reply, turn.answer, { empty, streaming: turn.status === 'pending' });
      renderTimeline(reply, turn);
      if (turn.status !== 'pending') renderReplyTelemetry(reply, turn);
      const resumable = last && turn.status === 'length';
      const status = resumable && summary.busy ? 'continuing' : turn.status;
      showOutcome(reply, status, resumable, turn.notice);
      renderActions(reply, turn, improveReply, chooseVersion);
      if (last) state.reply = reply;
    }
    renderReplyFiles(state.last);
    updateInference();
    renderContext(state.capacity, state.usage, state.progress);
    if (anchor && anchor !== state.last?.id) {
      document.querySelector(`[data-turn="${anchor}"] .reply-actions`)?.scrollIntoView({ block: 'nearest' });
    } else scrollToLatest(true);
  }

  const improveReply = handle((turn, reply) => generate(false, { turn, reply }));
  const chooseVersion = handle(async (turn, version) => {
    state.saving = true;
    update();
    try {
      const snapshot = await api('/api/dialogs/' + state.dialog.id + '/version', {
        revision: state.dialog.revision, turn, version,
      });
      renderDialog(snapshot, turn);
    } catch (error) {
      if (error.status === 409) renderDialog(await api('/api/dialogs/' + state.dialog.id));
      throw error;
    } finally {
      state.saving = false;
      update();
    }
  });

  function setSearch(enabled) {
    webSearch.setAttribute('aria-pressed', String(enabled));
    webSearch.title = enabled ? 'Qwen может искать, читать и открывать сайты. Нажмите, чтобы отключить.'
      : state.access === 'read' ? 'Поиск недоступен в режиме чтения' : 'Включить поиск по необходимости';
    webSearch.querySelector('span').textContent = enabled ? 'Поиск · авто' : 'Поиск';
    searchOptions.querySelector('span').textContent = state.webAuto || state.access === 'full'
      ? 'Без подтверждений' : 'DuckDuckGo';
    searchOptions.hidden = !enabled;
    if (!enabled) searchQuery.value = '';
  }

  function renderFiles() {
    const container = element('attachments');
    container.hidden = !state.draftFiles.length;
    container.replaceChildren();
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = null;
    for (const item of state.draftFiles) {
      const card = document.createElement('div');
      card.className = 'attachment';
      if (item.kind === 'media' && item.file.type.startsWith('image/')) {
        card.classList.add('attachment-image');
        const thumbnail = document.createElement('img');
        thumbnail.alt = '';
        previewUrl = URL.createObjectURL(item.file);
        thumbnail.src = previewUrl;
        card.append(thumbnail);
      }
      const name = document.createElement('span');
      name.className = 'attachment-label';
      name.textContent = item.file.name;
      name.title = item.file.name;
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'button attachment-remove';
      remove.textContent = '×';
      remove.title = 'Убрать вложение';
      remove.setAttribute('aria-label', 'Убрать файл ' + item.file.name);
      remove.onclick = () => {
        state.draftFiles = state.draftFiles.filter(file => file !== item);
        renderFiles();
        update();
      };
      card.append(name, remove);
      container.append(card);
    }
  }

  async function addFile(file) {
    if (!file) return;
    if (state.loading || state.flight || state.saving || state.dialog?.busy) {
      throw new Error('Дождитесь завершения текущей операции, чтобы добавить файл.');
    }
    if (file.size > FILE_LIMIT) throw new Error('Файл больше 24 МиБ.');
    if (/\.(txt|md)$/i.test(file.name)) {
      const dialog = state.dialog;
      const text = await file.text();
      if (dialog !== state.dialog || state.loading || state.flight) return;
      prompt.value = [prompt.value, text].filter(Boolean).join('\n\n');
      drafts.persist();
      editor.refresh();
      state.draftFiles.push({ file, kind: 'text' });
    } else if (MEDIA_TYPES.has(file.type)) {
      if (!file.size) throw new Error('Файл пуст.');
      state.draftFiles = [...state.draftFiles.filter(item => item.kind !== 'media'), { file, kind: 'media' }];
    } else {
      throw new Error('Выберите .txt, .md, PNG, JPEG, WebP, MP4, WebM или MOV.');
    }
    renderFiles();
    update();
    prompt.focus({ preventScroll: true });
  }

  async function openDialog(id) {
    cancelDictation();
    state.loading = true;
    update();
    try {
      const snapshot = id ? await api('/api/dialogs/' + id) : null;
      state.folder = null;
      closePreview();
      searchQuery.value = '';
      state.draftFiles = drafts.open(id, state.project, state.draftFiles);
      editor.collapse();
      renderFiles();
      renderDialog(snapshot);
      access.restore();
      if (!id) prompt.focus({ preventScroll: true });
    } finally {
      renderList();
      state.loading = false;
      update();
    }
  }

  function acceptTurn(event, draft, previousPrompt, target) {
    rememberDialog(event.dialog);
    access.save();
    if (draft.web_search) searchQuery.value = '';
    if (target) {
      const reply = showReply(continueReply);
      reply.block.classList.add('version-change');
      target.reply.block.after(reply.block);
      showOutcome(reply, 'improving');
      if (target.turn.id === state.last?.id) scrollToLatest(true);
      else reply.block.scrollIntoView({ block: 'nearest' });
      update();
      return reply;
    } else if (draft.continuation) {
      if (!state.last.answer) renderTimeline(state.reply, { ...state.last, reasoning: '' });
      showOutcome(state.reply, 'continuing', true);
    } else {
      if (prompt.value === previousPrompt) {
        prompt.value = '';
        editor.collapse();
      }
      state.historyMedia ||= state.draftFiles.some(item => item.kind === 'media');
      drafts.accepted(event.dialog.id);
      state.draftFiles = [];
      renderFiles();
      if (state.reply) state.reply.button.hidden = true;
      showUser(draft.prompt, event.attachments, event.dialog.id);
      state.reply = showReply(continueReply);
      state.earlierSegments.push(...replySegments(state.last));
      state.last = null;
      showOutcome(state.reply, 'pending');
      renderReplyFiles(null);
    }
    scrollToLatest(true);
    update();
    return state.reply;
  }

  async function generate(continuation, target = null) {
    cancelDictation();
    if (!tokenLimit.reportValidity()) return;
    const fresh = !continuation && !target;
    const hasMedia = target ? target.turn.attachments.some(file => file.kind !== 'text') : state.historyMedia;
    if (state.textOnly && (hasMedia || (fresh && state.draftFiles.some(item => item.kind === 'media')))) {
      report(new Error('В чате есть изображение или видео. Выгрузите модель и выберите «100K · Авто + Vision».'));
      return;
    }
    const controller = new AbortController();
    const previousPrompt = prompt.value;
    const draft = {
      dialog: state.dialog?.id ?? null, revision: state.dialog?.revision ?? 0,
      prompt: fresh ? previousPrompt.trim() : '', continuation, improve: target?.turn.id,
      access: state.access,
      web_search: !continuation && !searchOptions.hidden && state.access !== 'read',
      web_auto: Boolean(state.webAuto && !continuation && !searchOptions.hidden && state.access !== 'read'),
      search_query: continuation || searchOptions.hidden || state.access === 'read' ? '' : searchQuery.value.trim(),
      max_tokens: tokenLimit.valueAsNumber,
      project: state.dialog ? null : state.project,
      folder: state.dialog ? undefined : state.folder?.token,
      reasoning_effort: state.effort,
    };
    const files = fresh ? state.draftFiles.map(item => item.file) : [];
    let reply;
    let accepted = false;
    let renderedLocally = false;
    const previousAnswer = continuation ? state.last.answer : '';
    const previous = continuation ? state.last : null;
    let answer = previousAnswer;
    let receivedReasoning = false;
    let created = previous?.created_at;
    let phase = 'pending';
    let frame = null;
    let pendingText = '';
    let pendingReasoning = '';
    const clock = { start: performance.now(), thinking: 0, since: 0, chunks: 0, reasoning: 0 };
    const actions = [];
    function tick() {
      if (!reply) return;
      liveStats(state, clock, reply.activity);
      if (state.progress) renderContext(state.capacity, state.usage, state.progress);
    }
    const timer = setInterval(tick, 400);

    function flushStream() {
      if (frame !== null) cancelAnimationFrame(frame);
      frame = null;
      if (pendingReasoning) appendReasoning(reply, pendingReasoning);
      if (pendingText) appendAnswer(reply, pendingText);
      pendingText = '';
      pendingReasoning = '';
    }

    function finishThought() {
      flushStream();
      endReasoning(reply);
    }

    state.progress = null;
    state.live = null;
    state.firstTokenMs = null;
    state.flight = controller;
    update();
    updateInference();
    try {
      const result = await streamChat(draft, files, controller.signal, event => {
        if (Number.isFinite(event.first_token_ms)) {
          state.firstTokenMs = event.first_token_ms;
          updateInference();
        }
        if (event.dialog) {
          accepted = true;
          state.control = event.control;
          created = event.created_at;
          reply = acceptTurn(event, draft, previousPrompt, target);
          if (!continuation) setPlan(null, { turn: { id: event.turn, created_at: created } });
          tick();
        } else if (event.skills) {
          reply.showSkills(event.skills);
        } else if (event.approval) {
          access.ask(event.approval);
        } else if (event.action?.clarification) {
          finishThought();
          state.queue.shift();
          drawQueue();
          showTool(reply, event.action);
        } else if (event.preview_action) {
          performAction(event.preview_action).catch(report);
        } else if (event.extension) {
          showOutcome(reply, 'tool', false, null, 'Продолжает план · до ' + event.extension + ' раундов');
        } else if (event.update) {
          finishThought();
          addUpdate(reply, event.update);
          answer = '';
          showAnswer(reply, '', { streaming: true });
        } else if (event.compacting || event.compacted) {
          showOutcome(reply, 'compact', false, null, event.compacted ? 'Контекст сжат' :
            event.compacting === 'recent' ? 'Сохраняет детали последних сообщений…' : 'Сжимает раннюю историю…');
        } else if (event.round) {
          if (event.round > 1) {
            finishThought();
            reply.pendingTool?.remove();
            reply.pendingTool = reply.liveCode = null;
            answer = '';
            showAnswer(reply, '', { streaming: true });
          }
          state.progress = state.live = null;
          Object.assign(clock, { thinking: event.thinking_ms, since: 0, chunks: 0, reasoning: event.reasoning_total });
          phase = 'pending';
          showOutcome(reply, phase);
          tick();
        } else if (event.plan) {
          setPlan(event.plan, { live: true });
        } else if (event.calling || event.executing || event.action || event.recovery) {
          finishThought();
          phase = 'tool';
          if (clock.since) clock.thinking += performance.now() - clock.since;
          clock.since = 0;
          const label = event.recovery || (event.calling ? actionLabel({ name:event.calling })
            : (event.executing ? 'Выполняется · ' : '') + actionLabel(event.action || event.executing));
          if (event.calling && !['start_plan', 'complete_step'].includes(event.calling)) {
            showTool(reply, { name: event.calling }, true);
          } else if (event.recovery && reply.pendingTool) {
            reply.pendingTool.remove();
            reply.pendingTool = reply.liveCode = null;
          }
          if (event.action || event.executing) {
            showTool(reply, event.action || event.executing, !event.action);
          }
          if (event.action) {
            actions.push(event.action);
            browserStatus(reply.activity, actions);
            reply.activity.log.hidden = false;
            reply.activity.log.textContent += label + '\n';
          }
          showOutcome(reply, phase, false, null, label);
        } else if (event.tool_progress) {
          if (event.fragment) reply.liveCode?.feed(event.fragment);
          clock.chunks++;
        } else if (event.searching) {
          showOutcome(reply, 'searching', false, null, event);
        } else if (event.search) {
          showSources(reply, event.search);
          showOutcome(reply, target ? 'improving' : 'pending');
        } else if (event.progress) {
          state.progress = event.progress;
          renderContext(state.capacity, state.usage, state.progress);
          updateInference();
          if (phase === 'pending' || phase === 'reading') {
            phase = 'reading';
            showOutcome(reply, phase, continuation, null, event.progress);
          }
        } else if (event.reasoning) {
          clock.since ||= performance.now();
          clock.chunks++;
          clock.reasoning++;
          receivedReasoning = true;
          pendingReasoning += event.reasoning;
          if (phase !== 'writing' && phase !== 'thinking') {
            phase = 'thinking';
            showOutcome(reply, phase, continuation);
            tick();
          }
        } else if (event.text) {
          if (pendingReasoning || reply.thought) finishThought();
          if (clock.since) clock.thinking += performance.now() - clock.since;
          clock.since = 0;
          clock.chunks++;
          answer += event.text;
          pendingText += event.text;
          if (phase !== 'writing') {
            phase = 'writing';
            showOutcome(reply, phase, continuation);
          }
        }
        if (frame === null && (pendingText || pendingReasoning)) frame = requestAnimationFrame(flushStream);
      });
      finishThought();
      clearInterval(timer);
      if (target) return; // Restore the selected version, metrics and controls from the committed turn.
      const kind = result.metrics.finish === 'length' ? 'length' : 'finished';
      const segments = previous?.segments ?? (previous?.metrics ? [previous.metrics] : []);
      state.last = { answer, status: kind, created_at: created, segments: [...segments, result.metrics], ...result };
      showAnswer(state.reply, answer, { empty: receivedReasoning && kind === 'length' ? '' : 'Ответ пуст.' });
      showOutcome(state.reply, kind, kind === 'length');
      renderReplyTelemetry(state.reply, state.last);
      setPlan(replySegments(state.last).findLast(s => s.plan?.length)?.plan);
      renderReplyFiles(state.last);
      state.usage = result.metrics;
      state.progress = null;
      renderContext(state.capacity, state.usage, state.progress);
      scrollToLatest();
      renderedLocally = true;
    } catch (error) {
      if (reply) finishThought();
      if (accepted && !target) {
        const kind = error.name === 'AbortError' ? 'stopped' : 'failed';
        showAnswer(state.reply, continuation ? previousAnswer : answer, { empty: continuation ? 'Ответ пуст.' : '' });
        if (continuation) renderTimeline(state.reply, previous);
        if (!continuation) state.last = { answer, status: kind };
        showOutcome(state.reply, kind, continuation, continuation ? kind : null);
        if (continuation && error.code === 'ram_low') {
          state.reply.label.textContent = error.message;
          renderedLocally = true;
          return;
        }
      } else if (error.status === 409 && state.dialog) {
        try {
          renderDialog(await api('/api/dialogs/' + state.dialog.id));
        } catch (refreshError) {
          report(refreshError);
          return;
        }
        report(new Error('История обновилась. Отправьте сообщение повторно.'));
        return;
      }
      if (error.name !== 'AbortError') report(error);
    } finally {
      clearInterval(timer);
      state.progress = null;
      state.control = null;
      if (state.queue.length) {
        prompt.value = [...state.queue, prompt.value].filter(Boolean).join('\n');
        state.queue = [];
        drafts.persist();
        editor.refresh();
        drawQueue();
      }
      access.finish();
      try {
        if (target && reply) {
          reply.stream?.dispose();
          reply.block.remove();
        }
        if (accepted) await refreshSavedDialog(renderedLocally, target?.turn.id);
      } catch (error) {
        report(error);
      } finally {
        state.flight = null;
        update();
        updateInference();
      }
    }
  }

  function continueReply() {
    if (state.reply?.button.disabled || state.last?.status !== 'length') return;
    return generate(true);
  }

  async function changeLevel() {
    const effort = level.value;
    if (state.dialog) {
      state.saving = true;
      update();
      try {
        const result = await api('/api/dialogs/' + state.dialog.id + '/settings', {
          revision: state.dialog.revision, reasoning_effort: effort,
        });
        rememberDialog(result);
        state.effort = result.effort;
      } catch (error) {
        if (error.status === 409) renderDialog(await api('/api/dialogs/' + state.dialog.id));
        throw error;
      } finally {
        state.saving = false;
        level.value = state.effort;
        update();
      }
    } else {
      state.effort = effort;
    }
  }

  async function refreshSavedDialog(keepLocalReply = false, anchor = null) {
    const current = state.dialog;
    if (!current?.busy || state.loading) return;
    const snapshot = await api('/api/dialogs/' + current.id);
    if (current !== state.dialog || state.loading) return;
    if (snapshot.busy) return;
    const { turns, ...summary } = snapshot;
    const saved = turns.at(-1);
    if (keepLocalReply && saved && saved.answer === state.last?.answer &&
        saved.status === state.last.status && saved.run === state.last.run) {
      state.last = saved;
      state.historyMedia = turns.some(turn => turn.id > (summary.memory_through ?? 0) &&
        turn.attachments.some(file => file.kind !== 'text'));
      // Keep live disclosures, decoded screenshots and scroll anchors in place.
      renderActions(state.reply, saved, improveReply, chooseVersion);
      rememberDialog(summary);
    } else {
      renderDialog(snapshot, anchor);
    }
  }

  function downloadAnswer() {
    if (!state.last?.answer) return;
    const url = URL.createObjectURL(new Blob([state.last.answer], { type: 'text/plain;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    const name = state.dialog.title.replace(/[<>:"/\\|?*]/g, '_');
    link.download = 'Ответ Qwen - ' + name + '.txt';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function handle(task) {
    return async (...args) => {
      try { await task(...args); } catch (error) { report(error); }
    };
  }

  state.queue = [];
  function drawQueue() {
    const status = element('queued');
    status.hidden = !state.queue.length;
    status.textContent = 'На следующем шаге · ' + state.queue.join(' · ');
    status.title = state.queue.join('\n');
  }
  async function steer() {
    const message = prompt.value.trim(), token = state.control;
    state.posting = true;
    state.queue.push(message);
    prompt.value = '';
    drafts.persist();
    editor.refresh();
    drawQueue();
    update();
    try {
      await api('/api/run-control', {token, message});
    } catch (error) {
      if (state.control === token) {
        state.queue.pop();
        prompt.value = [message, prompt.value].filter(Boolean).join('\n');
        drafts.persist();
        editor.refresh();
        drawQueue();
      }
      throw error;
    } finally {
      state.posting = false;
      update();
    }
  }

  element('composer').onsubmit = handle(event => {
    event.preventDefault();
    if (!element('send').disabled) return state.control ? steer() : generate(false);
  });
  prompt.onkeydown = event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      element('composer').requestSubmit();
    }
  };
  element('attach').onclick = () => input.click();
  input.onchange = handle(async () => {
    try { await addFile(input.files[0]); } finally { input.value = ''; }
  });
  level.onchange = handle(changeLevel);
  webSearch.onclick = () => {
    searchEnabled = !searchEnabled;
    localStorage.setItem('qwen-web-search', searchEnabled ? 'on' : 'off');
    setSearch(searchEnabled);
  };
  window.addEventListener('storage', event => {
    if (event.key === 'qwen-web-search') {
      searchEnabled = event.newValue !== 'off';
      setSearch(searchEnabled && state.access !== 'read');
    }
  });
  element('clear').onclick = handle(() => openDialog(''));
  element('stop').onclick = () => state.flight?.abort();
  element('download').onclick = downloadAnswer;

  return {
    get busy() { return Boolean(state.flight || state.dialog?.busy); },
    connection(status) {
      state.toolAccess = status.tool_access;
      element('access-warning').hidden = Boolean(state.toolAccess);
      element('access').hidden = !state.toolAccess;
      state.connected = status.connected;
      state.textOnly = status.profile === 'text-100k';
      state.capacity = status.max_context ?? null;
      state.live = status.inference ?? null;
      renderContext(state.capacity, state.usage, state.progress);
      updateInference();
      update();
    },
    async initialize() {
      try {
        [state.list, state.projects] = await Promise.all([api('/api/dialogs'), api('/api/projects')]);
        const query = new URLSearchParams(location.search);
        const id = query.get('dialog');
        const project = query.get('project');
        state.project = state.projects.some(item => item.id === project) ? project : null;
        await openDialog(state.list.some(dialog => dialog.id === id) ? id : '');
      } finally {
        renderList();
        state.loading = false;
        update();
      }
    },
    async refreshPending() {
      if (!state.flight) await refreshSavedDialog();
    },
  };
}
