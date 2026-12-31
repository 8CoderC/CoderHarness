// Keep unsent text per tab. Files stay in memory and expire on reload.
export function createDrafts(prompt, report) {
  const attachments = new Map();
  let current;
  let timer;
  let warned = false;

  function persist() {
    clearTimeout(timer);
    if (!current) return;
    try {
      if (prompt.value) sessionStorage.setItem(current, prompt.value);
      else sessionStorage.removeItem(current);
    } catch (error) {
      if (!warned) report(new Error('Браузер не сохранил черновик. ' + error.message));
      warned = true;
    }
  }
  prompt.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(persist, 240);
  });
  window.addEventListener('pagehide', persist);
  return {
    open(id, project, files) {
      if (current && files.length) attachments.set(current, files);
      else attachments.delete(current);
      persist();
      current = 'qwen-draft:' + (id || 'new:' + (project || 'all'));
      prompt.value = sessionStorage.getItem(current) || '';
      return attachments.get(current) || [];
    },
    forget(id) {
      const key = 'qwen-draft:' + id;
      attachments.delete(key);
      if (current === key) {
        clearTimeout(timer);
        current = null;
      }
      sessionStorage.removeItem(key);
    },
    accepted(id) {
      clearTimeout(timer);
      attachments.delete(current);
      sessionStorage.removeItem(current);
      current = 'qwen-draft:' + id;
      persist();
    },
    persist,
  };
}
