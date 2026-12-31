(() => {
  const label = document.createElement('output');
  label.setAttribute('aria-label', 'Замер кадров');
  label.style.cssText = 'position:fixed;z-index:9999;left:12px;bottom:12px;padding:8px 12px;' +
    'background:#282120;color:#fffaf5;border-radius:6px;font:14px system-ui;pointer-events:none';
  label.textContent = 'Ожидание WebGL';
  document.body.append(label);

  let firstCanvasFrame;
  let firstSample;
  let frames = 0;
  const warmup = 1500;
  const duration = 4000;
  const deadline = performance.now() + 18000;
  function count(timestamp) {
    const canvas = document.querySelector('canvas');
    if (!canvas) {
      if (timestamp < deadline) requestAnimationFrame(count);
      else label.textContent = 'WebGL не запустился';
      return;
    }
    firstCanvasFrame ??= timestamp;
    if (timestamp - firstCanvasFrame < warmup) {
      requestAnimationFrame(count);
      return;
    }
    label.textContent = 'Измеряю частоту кадров…';
    firstSample ??= timestamp;
    const elapsed = timestamp - firstSample;
    if (elapsed >= duration) {
      label.textContent = `${(frames / (elapsed / 1000)).toFixed(1)} FPS · ${innerWidth} × ${innerHeight}`;
      return;
    }
    frames += 1;
    requestAnimationFrame(count);
  }
  requestAnimationFrame(count);
})();
