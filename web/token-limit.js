const STORAGE_KEY = 'qwen-lab-token-limit';

export function configureTokenLimit(input, half, double) {
  const min = Number(input.min);
  const max = Number(input.max);
  const valid = value => Number.isInteger(value) && value >= min && value <= max;
  const saved = Number(localStorage.getItem(STORAGE_KEY));
  let limit = Number.isInteger(saved) && saved > 0
    ? Math.max(min, Math.min(max, saved)) : Number(input.defaultValue);

  function refreshButtons() {
    document.getElementById('limit-label').textContent = new Intl.NumberFormat('ru').format(limit);
    half.disabled = limit <= min;
    double.disabled = limit >= max;
  }

  function apply(value) {
    limit = value;
    input.value = String(limit);
    localStorage.setItem(STORAGE_KEY, String(limit));
    refreshButtons();
  }

  input.value = String(limit);
  refreshButtons();
  input.addEventListener('input', () => {
    if (!valid(input.valueAsNumber)) return;
    limit = input.valueAsNumber;
    localStorage.setItem(STORAGE_KEY, String(limit));
    refreshButtons();
  });
  input.addEventListener('change', () => {
    const value = input.valueAsNumber;
    apply(Number.isFinite(value) ? Math.max(min, Math.min(max, Math.round(value))) : limit);
  });
  input.addEventListener('keydown', event => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    input.blur();
  });
  half.onclick = () => apply(Math.max(min, Math.floor(limit / 2)));
  double.onclick = () => apply(Math.min(max, limit * 2));
}
