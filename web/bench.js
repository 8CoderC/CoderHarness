import { api } from './api.js';

export const labels = {
  'auto-100k': '100K · Авто + Vision',
  'text-100k': '100K · Только текст',
};

export const number = (value, precision = 0) => value == null ? '—' :
  new Intl.NumberFormat('ru-RU', { maximumFractionDigits: precision }).format(value);

export function format(value, unit, scale = 1) {
  return value == null ? '—' : `${number(value / scale, 1)} ${unit}`;
}

function scenarioName(row) {
  if (row.scenario.startsWith('sakura-')) return `Sakura ${row.scenario.split('-').at(-1)}`;
  return { 'long-first': 'Длинный вход', 'long-followup': 'Продолжение',
    'vision-image': 'Изображение', 'vision-video': 'Видео' }[row.scenario] || row.scenario;
}

export async function renderResults(table, empty) {
  const rows = await api('/api/results');
  empty.hidden = Boolean(rows.length);
  table.replaceChildren(...rows.map(row => {
    const tr = document.createElement('tr');
    const when = `${row.run.slice(6, 8)}.${row.run.slice(4, 6)} ${row.run.slice(9, 11)}:${row.run.slice(11, 13)}`;
    const values = [labels[row.profile], scenarioName(row), when, format(row.ttft_ms, 'с', 1000),
      format(row.decode_tps, 'ток/с'), number(row.cached_tokens), format(row.vram_peak_mib, 'МиБ'),
      format(row.vram_min_free_mib, 'МиБ'), format(row.ram_min_available_mib, 'МиБ')];
    for (const value of values) tr.insertCell().textContent = value;
    const answer = tr.insertCell();
    const link = document.createElement('a');
    link.href = row.answer;
    link.textContent = row.error ? 'Частичный .txt' : '.txt';
    link.setAttribute('aria-label', `Скачать ответ: ${scenarioName(row)}, ${labels[row.profile]}`);
    answer.append(link);
    if (row.preview) {
      const preview = document.createElement('a');
      preview.href = row.preview;
      preview.target = '_blank';
      preview.rel = 'noopener';
      preview.textContent = 'Открыть диораму';
      const fps = preview.cloneNode();
      fps.href = `${row.preview}?fps=1`;
      fps.textContent = 'FPS';
      fps.setAttribute('aria-label', 'Открыть диораму с замером кадров');
      answer.append(' · ', preview, ' · ', fps);
    }
    tr.title = row.error || row.run;
    return tr;
  }));
}
