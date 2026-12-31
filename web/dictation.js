// Browser recognition only. No recording or automatic submission by Coder Harness.
export function setupDictation(input, report) {
  const button = document.getElementById('dictate');
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  let active = null;

  function state(running) {
    button.setAttribute('aria-pressed', String(running));
    button.title = running ? 'Остановить диктовку' : 'Голосовой ввод · Русский. Chrome может отправить звук службе распознавания.';
    button.setAttribute('aria-label', running ? 'Остановить диктовку' : 'Голосовой ввод');
  }
  state(false);
  if (!Recognition) {
    button.disabled = true;
    button.title = 'Голосовой ввод недоступен в этом браузере. Попробуйте Chrome.';
  }

  function cancel() {
    const previous = active;
    active = null;
    previous?.abort();
    state(false);
  }
  input.addEventListener('beforeinput', cancel);
  window.addEventListener('pagehide', cancel);
  button.onclick = () => {
    if (active) return active.stop();
    const recognition = new Recognition();
    const before = input.value.slice(0, input.selectionStart);
    const after = input.value.slice(input.selectionEnd);
    const prefix = before && !/\s$/.test(before) ? before + ' ' : before;
    const suffix = after && !/^[\s.,!?:;]/.test(after) ? ' ' + after : after;
    active = recognition;
    recognition.lang = 'ru-RU';
    recognition.interimResults = true;
    recognition.continuous = true;
    recognition.onresult = event => {
      if (recognition !== active) return;
      const text = Array.from(event.results, result => result[0].transcript.trim()).filter(Boolean).join(' ');
      if (!text) return;
      input.value = prefix + text + suffix;
      const caret = prefix.length + text.length;
      input.setSelectionRange(caret, caret);
      input.dispatchEvent(new Event('input', {bubbles:true}));
      input.scrollTop = input.scrollHeight;
    };
    recognition.onend = () => {
      if (recognition !== active) return;
      active = null;
      state(false);
      input.focus({preventScroll:true});
    };
    recognition.onerror = e => {
      if (recognition !== active) return;
      const errors = {
        'not-allowed':'Разрешите доступ к микрофону для Coder Harness в Chrome.',
        'service-not-allowed':'Сервис распознавания речи недоступен в браузере.',
        'no-speech':'Речь не слышна. Проверьте микрофон и попробуйте ещё раз.',
        'audio-capture':'Не удалось подключиться к микрофону.',
        network:'Chrome не удалось подключиться к службе распознавания речи.',
      };
      if (e.error !== 'aborted') report(new Error(errors[e.error] || 'Не удалось распознать речь.'));
      recognition.onend();
    };
    try {
      recognition.start();
      state(true);
    } catch (error) {
      cancel();
      report(error);
    }
  };
  return cancel;
}
