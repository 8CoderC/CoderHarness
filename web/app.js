import { api } from './api.js';
import { configureWorkspace } from './workspace.js';
import { createChat } from './chat.js';
import { format, labels, number, renderResults } from './bench.js';

const element = id => document.getElementById(id);
const state = { status: {}, pending: false };
const profile = element('profile');
const banner = element('error');
const PROFILE_PREFERENCE = 'qwen-lab-profile';
let errorTimer;

function report(error) {
  const modal = document.querySelector('dialog[open]');
  (modal || document.body).append(banner);
  banner.textContent = error.message;
  banner.hidden = false;
  clearTimeout(errorTimer);
  errorTimer = setTimeout(() => { banner.hidden = true; }, 8500);
}

const chat = createChat(report, updateActions);
configureWorkspace();

function updateActions() {
  element('engine').disabled = state.pending || chat.busy || state.status.production || state.status.mode === 'benchmark';
  profile.disabled = Boolean(state.pending || state.status.mode || state.status.production);
  element('run-benchmark').disabled = Boolean(state.pending || state.status.mode || state.status.production);
}

function renderHardware({ memory, hardware, cleanup }) {
  const { ram_available_mib: available, ram_total_mib: total, system_cache_mib: cache } = memory ?? {};
  const { cpu_percent: cpu, gpu_percent: gpu, vram_used_mib: used, vram_total_mib: vram, disks = [] } = hardware ?? {};
  element('ram-available').textContent = format(available, 'ГиБ', 1024);
  element('vram-free').textContent = format(hardware?.vram_free_mib, 'ГиБ', 1024);
  element('system-cache').textContent = format(cache, 'ГиБ', 1024);
  element('ram-load').textContent = Number.isFinite(available) && total > 0
    ? format(100 * (total - available) / total, '%') : '—';
  element('cpu-load').textContent = format(cpu, '%');
  element('gpu-load').textContent = format(gpu, '%');
  element('vram-usage').textContent = Number.isFinite(used) && vram > 0
    ? `${number(used / 1024)} / ${format(vram, 'ГиБ', 1024)}` : '—';

  const activity = element('disk-activity');
  const rows = disks.length ? disks : [{ name: 'Диски' }];
  activity.replaceChildren(...rows.map(disk => {
    const row = document.createElement('div');
    const name = document.createElement('dt');
    name.textContent = disk.name.replace(/^PhysicalDrive(\d+)$/, 'Диск $1');
    const rates = document.createElement('dd');
    rates.textContent = disk.read_mib_s == null ? '—'
      : `${number(disk.read_mib_s)} / ${format(disk.write_mib_s, 'МиБ/с')}`;
    row.append(name, rates);
    return row;
  }));
  const release = element('cleanup-memory');
  const before = cleanup?.before_stop?.ram_available_mib;
  const after = cleanup?.after_stop?.ram_available_mib;
  release.hidden = before == null || after == null;
  if (!release.hidden) {
    release.textContent = `RAM при выгрузке ${number(before / 1024)} → ${format(after, 'ГиБ', 1024)}`;
  }
}

function addProfile(name, defaultProfile) {
  profile.add(new Option(labels[name], name, name === defaultProfile, name === defaultProfile));
  const label = document.createElement('label');
  const checkbox = document.createElement('input');
  checkbox.type = 'checkbox';
  checkbox.value = name;
  checkbox.checked = [defaultProfile, 'text-100k'].includes(name);
  label.append(checkbox, labels[name]);
  element('benchmark-profiles').append(label);
}

async function refreshStatus() {
  const status = await api('/api/status');
  state.status = status;
  if (!profile.options.length) {
    status.profiles.filter(name => Object.hasOwn(labels, name)).forEach(name => addProfile(name, status.default_profile));
    const saved = localStorage.getItem(PROFILE_PREFERENCE);
    if (Object.hasOwn(labels, saved)) profile.value = saved;
    else localStorage.removeItem(PROFILE_PREFERENCE);
  }
  if (Object.hasOwn(labels, status.profile)) profile.value = status.profile;
  const indicator = element('status');
  indicator.dataset.ready = status.connected;
  indicator.lastChild.textContent = status.connected ? 'Qwen подключён' : 'Qwen не подключён';
  const endpoint = element('endpoint');
  endpoint.textContent = status.port ? `127.0.0.1:${status.port}` : '';
  endpoint.hidden = !status.port;
  const engine = element('engine');
  const started = status.mode === 'chat';
  const loading = started && !status.ready;
  const name = loading ? 'Отменить запуск' : started ? 'Выгрузить модель' : 'Загрузить модель';
  engine.title = status.production ? 'Подключён внешний сервер Basalt' : name;
  engine.setAttribute('aria-label', name);
  engine.querySelector('span').textContent = name;
  engine.dataset.working = String(loading);
  engine.querySelector('path').setAttribute('d', loading ? 'M20 12a8 8 0 1 1-8-8'
    : started ? 'M6 6h12v12H6z' : 'M8 5l11 7-11 7z');
  renderHardware(status);
  const engineMessage = element('engine-message');
  const message = status.connected && status.ready ? '' : status.message;
  engineMessage.hidden = !message;
  if (engineMessage.textContent !== message) engineMessage.textContent = message;
  element('benchmark-status').hidden = status.mode !== 'benchmark' || !status.message;
  element('benchmark-status').textContent = status.message;
  chat.connection(status);
}

const loadResults = () => renderResults(element('results'), element('no-results'));
const action = fn => async (...args) => {
  try { await fn(...args); } catch (error) { report(error); }
};

const bench = element('bench-modal');
element('open-bench').onclick = action(async () => {
  bench.showModal();
  await loadResults();
});
element('engine').onclick = action(async () => {
  const start = state.status.mode !== 'chat';
  state.pending = true;
  updateActions();
  try {
    await api(start ? '/api/engine/start' : '/api/engine/stop', start ? { profile: profile.value } : {});
    await refreshStatus();
  } finally {
    state.pending = false;
    updateActions();
  }
});
profile.onchange = () => localStorage.setItem(PROFILE_PREFERENCE, profile.value);
element('run-benchmark').onclick = action(async () => {
  const profiles = Array.from(document.querySelectorAll('#benchmark-profiles input:checked'), item => item.value);
  await api('/api/benchmark', { profiles, vision: element('benchmark-vision').checked });
  await refreshStatus();
});
element('reload-results').onclick = action(loadResults);
action(chat.initialize)();
action(refreshStatus)();
const pollStatus = action(async () => {
  const wasTesting = state.status.mode === 'benchmark';
  try {
    await refreshStatus();
    await chat.refreshPending();
    if (bench.open && (wasTesting || state.status.mode === 'benchmark')) await loadResults();
  } finally {
    setTimeout(pollStatus, chat.busy ? 1000 : 3000);
  }
});
setTimeout(pollStatus, 1000);
