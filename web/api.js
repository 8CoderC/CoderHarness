const RAM_GUARD = /RAM low\s*\((\d+)\s+MiB free\s*<\s*(\d+)\s+MiB guard\)/i;

function responseError(detail, status) {
  const message = (typeof detail === 'string' ? detail : detail?.message) || `HTTP ${status}`;
  const ram = message.match(RAM_GUARD);
  const error = new Error(ram
    ? `Basalt остановил запрос из-за нехватки оперативной памяти. Доступно ${ram[1]} МиБ при пороге ${ram[2]} МиБ. Освободите RAM и повторите запрос.`
    : message);
  if (ram) error.code = 'ram_low';
  error.status = status;
  return error;
}

export async function api(path, payload) {
  const response = await fetch(path, payload === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  });
  const value = await response.json();
  if (!response.ok) throw responseError(value.error, response.status);
  return value;
}

export async function streamChat(payload, files, signal, onEvent) {
  const form = new FormData();
  form.append('request', JSON.stringify(payload));
  for (const file of files) form.append('files', file);
  const response = await fetch('/api/dialogs/chat', {
    method: 'POST', headers: { 'X-Qwen-Tools': '1', 'X-Qwen-Preview': '1' }, body: form, signal,
  });
  if (!response.ok) throw responseError((await response.json()).error, response.status);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  async function* events() {
    while (true) {
      let boundary;
      while ((boundary = buffer.indexOf('\n\n')) !== -1) {
        const line = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        if (line.startsWith('data: ')) yield JSON.parse(line.slice(6));
      }
      const { done, value } = await reader.read();
      if (done) return;
      buffer += value;
    }
  }
  const stream = events();
  try {
    while (true) {
      const { done, value: event } = await stream.next();
      if (done) break;
      if (event.error) throw responseError(event.error, response.status);
      if (event.metrics) return event;
      onEvent(event);
    }
    throw new Error('Соединение завершилось до получения метрик.');
  } finally {
    // Closing the reader is best-effort when the browser already aborted the request.
    if (!signal.aborted) await reader.cancel();
  }
}
