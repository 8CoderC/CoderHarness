// Runs inside the sandbox. The only return channel is a one-use MessagePort from the tab.
export function installCapture() {
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
  const warnings = [];
  addEventListener('error', e => {
    if (warnings.length < 5) warnings.push(e.message || 'Ошибка ресурса ' + (e.target.src || ''));
  }, true);
  addEventListener('unhandledrejection', e => {
    if (warnings.length < 5) warnings.push(String(e.reason));
  });

  // WebGL clears the drawing buffer after compositing. Keep the last draw for still scenes.
  const context = HTMLCanvasElement.prototype.getContext;
  const surfaces = new WeakMap();
  HTMLCanvasElement.prototype.getContext = function(type, options, ...args) {
    if (/^(webgl2?|experimental-webgl)$/.test(type)) options = { ...options, preserveDrawingBuffer: true };
    const ctx = context.call(this, type, options, ...args);
    if (type === '2d' && ctx) surfaces.set(this, ctx);
    return ctx;
  };

  const pointerId = 100001;
  for (const name of ['setPointerCapture', 'releasePointerCapture']) {
    const native = Element.prototype[name];
    Element.prototype[name] = function(id) {
      if (id !== pointerId) return native.call(this, id);
    };
  }
  async function interact(cmd) {
    const {action, selector, text, delta, to_x, to_y} = cmd;
    let {x, y} = cmd;
    if (!['drag', 'click', 'fill', 'scroll'].includes(action)) return;
    let target;
    if (selector) {
      target = document.querySelector(selector);
      if (!target) throw Error('Элемент не найден');
      target.scrollIntoView({block:'nearest'});
      const box = target.getBoundingClientRect();
      x = box.left + box.width / 2;
      y = box.top + box.height / 2;
    } else if (action === 'scroll') {
      x ??= innerWidth / 2;
      y ??= innerHeight / 2;
    }
    function valid(x,y) {
      return Number.isFinite(x) && Number.isFinite(y) && x >= 0 && y >= 0 && x < innerWidth && y < innerHeight;
    }
    if (!valid(x,y) || (action === 'drag' && !valid(to_x,to_y))) {
      throw Error('Координаты за пределами страницы ' + innerWidth + ' × ' + innerHeight);
    }
    target ||= document.elementFromPoint(x, y);
    if (!target) throw Error('Нет элемента в точке');
    if (action === 'fill') {
      target.focus();
      if (target.isContentEditable) target.textContent = text;
      else if ('value' in target && target.type !== 'file') target.value = text;
      else throw Error('Нужно поле ввода');
      for (const type of ['input','change']) target.dispatchEvent(new Event(type, {bubbles:true}));
      return;
    }
    const common = {bubbles:true, cancelable:true, view:window, clientX:x, clientY:y};
    if (action === 'scroll') {
      if (target.dispatchEvent(new WheelEvent('wheel', {...common,deltaY:delta}))) {
        let scroller = target;
        while (scroller && scroller.scrollHeight <= scroller.clientHeight) scroller = scroller.parentElement;
        (scroller || document.scrollingElement)?.scrollBy(0, delta);
      }
      return;
    }
    const cursor = document.createElement('div');
    cursor.style.cssText = 'position:fixed;pointer-events:none;z-index:2147483647;width:10px;height:10px;border-radius:50%;background:#202020;border:2px solid white;transform:translate(-50%,-50%)';
    document.body.append(cursor);
    function dispatch(type, px, py, buttons) {
      cursor.style.left = px + 'px';
      cursor.style.top = py + 'px';
      const params = {...common, clientX:px, clientY:py, buttons, button:type === 'move' ? -1 : 0};
      target.dispatchEvent(new PointerEvent('pointer' + type, {...params, pointerId, isPrimary:true, pointerType:'mouse'}));
      target.dispatchEvent(new MouseEvent('mouse' + type, {...params, button:0}));
    }
    try {
      dispatch('down', x, y, 1);
      if (action === 'drag') {
        for (let i = 1; i <= 30; i++) {
          dispatch('move', x + (to_x - x) * i / 30, y + (to_y - y) * i / 30, 1);
          await wait(26);
        }
        dispatch('up', to_x, to_y, 0);
      } else {
        await wait(100);
        dispatch('up', x, y, 0);
        target.focus?.({preventScroll:true});
        target.dispatchEvent(new MouseEvent('click', common));
      }
    } finally {
      cursor.remove();
    }
  }

  function surface(w, h) {
    const c = document.createElement('canvas');
    c.width = Math.max(1, Math.round(w));
    c.height = Math.max(1, Math.round(h));
    return c;
  }

  // Only the generated canvas can be recorded. No screen capture, microphone or tab access.
  async function motion(canvas, force, notes) {
    if (!canvas || !window.MediaRecorder || !canvas.captureStream) return null;
    const probe = surface(96, 64);
    const ctx = probe.getContext('2d', {willReadFrequently:true});
    function sample() {
      ctx.drawImage(canvas, 0, 0, 96, 64);
      return probe.toDataURL();
    }
    if (!force) {
      const first = sample();
      await wait(260);
      if (sample() === first) return null;
    }
    const stream = canvas.captureStream(24);
    let monitor;
    try {
      const recorder = new MediaRecorder(stream, {mimeType:'video/webm;codecs=vp8', videoBitsPerSecond:8000000});
      const chunks = [];
      const done = new Promise((resolve, reject) => {
        recorder.ondataavailable = e => { if (e.data.size) chunks.push(e.data); };
        recorder.onerror = () => reject(Error('Ошибка записи'));
        recorder.onstop = resolve;
      });
      let last = sample(), changed = 0, total = 0, still = 0, longest = 0;
      const start = performance.now();
      monitor = setInterval(() => {
        const current = sample();
        total++;
        if (last !== current) { changed++; still = 0; }
        else longest = Math.max(longest, ++still);
        last = current;
      }, 200);
      recorder.start(1000);
      await wait(force ? 12000 : 10000);
      const elapsed = (performance.now() - start) / 1000;
      recorder.stop();
      await done;
      const blob = new Blob(chunks, {type:'video/webm'});
      const report = 'Canvas ' + canvas.width + ' × ' + canvas.height + ', наблюдение ' + elapsed.toFixed(1) +
        ' с. Изменений миниатюры ' + changed + ' из ' + total + ', подряд без изменений до ' +
        (longest * .2).toFixed(1) + ' с.';
      if (longest >= 6 || !changed) notes.push('Возможна остановка движения. ' + report);
      if (blob.size < 256 || blob.size > 14000000 || !changed || (longest >= 20 && changed < total * .1)) {
        notes.push('Нет пригодного видео. Проверь ошибки и запусти motion после исправлений.');
        return { report };
      }
      const clip = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(Error('Ошибка чтения видео'));
        reader.readAsDataURL(blob);
      });
      return { clip, report };
    } finally {
      clearInterval(monitor);
      stream.getTracks().forEach(t => t.stop());
    }
  }

  let last;
  function crop(cmd) {
    if (!last || last.width !== innerWidth || last.height !== innerHeight || last.left !== scrollX || last.top !== scrollY)
      throw Error('Размер или положение изменились. Сначала запроси screenshot.');
    let {x, y, to_x:right, to_y:bottom} = cmd;
    if (cmd.selector) {
      const node = document.querySelector(cmd.selector);
      const rect = node && last.boxes.get(node);
      if (!rect) throw Error('Элемента не было на полном кадре. Проверь selector и запроси screenshot.');
      x = Math.max(0, Math.floor(rect.left));
      y = Math.max(0, Math.floor(rect.top));
      right = Math.min(innerWidth, Math.ceil(rect.right));
      bottom = Math.min(innerHeight, Math.ceil(rect.bottom));
    }
    if (![x,y,right,bottom].every(Number.isInteger) || x<0 || y<0 || right<=x || bottom<=y ||
        right>innerWidth || bottom>innerHeight)
      throw Error('Нужны углы x,y и to_x,to_y внутри ' + innerWidth + ' × ' + innerHeight + ' или selector.');
    const part = surface(right-x, bottom-y);
    part.getContext('2d').drawImage(last.image, x,y,part.width,part.height, 0,0,part.width,part.height);
    return {image:part.toDataURL(), width:part.width, height:part.height, warnings:last.notes,
      description:'Фрагмент последнего полного снимка ' + innerWidth + ' × ' + innerHeight +
        ' от (' + x + ', ' + y + ') до (' + right + ', ' + bottom + '). Следующие координаты от начала полной страницы.'};
  }

  // Paint a temporary, inert subtree with Chrome's layout engine. It shares the loaded
  // stylesheets, including project CSS. Keep the live game and its input state intact.
  async function paint(notes) {
    const w = innerWidth, h = innerHeight;
    const image = surface(w,h), ctx = image.getContext('2d', {willReadFrequently:true});
    const boxes = new WeakMap(), labels = [];
    const root = document.documentElement.cloneNode(true);
    const originals = document.querySelectorAll('*');
    const copies = [root, ...root.querySelectorAll('*')];
    const scrollers = [], bitmaps = [];
    for (let i=0; i<copies.length; i++) {
      const node = copies[i], original = originals[i];
      if (node.matches('script,base,meta,iframe,object,embed,link,style,source,video,audio')) {
        node.remove();
        continue;
      }
      for (const attr of [...node.attributes]) if (/^on/i.test(attr.name)) node.removeAttribute(attr.name);
      node.removeAttribute('autofocus');
      const rect = original.getBoundingClientRect();
      boxes.set(original, rect);
      if (rect.width && rect.height && labels.length < 18 && (original.id || original.localName === 'canvas')) {
        labels.push((original.id ? '#' + original.id.slice(0,50) : 'canvas') + ' [' +
          [rect.left,rect.top,rect.right,rect.bottom].map(Math.round).join(',') + ']');
      }
      if (original !== document.scrollingElement && (original.scrollTop || original.scrollLeft))
        scrollers.push([node, original.scrollLeft, original.scrollTop]);
      if (node.localName === 'canvas' && original.width && original.height) {
        // A nested accelerated canvas may be painted at the viewport origin by
        // drawElementImage. Freeze the pixels in the canvas's own CSS content box.
        const bitmap = new Image();
        bitmap.src = original.toDataURL();
        bitmaps.push(bitmap.decode());
        const background = getComputedStyle(original).backgroundImage;
        node.style.setProperty('background-image','url("' + bitmap.src + '")' +
          (background === 'none' ? '' : ',' + background),'important');
        node.style.setProperty('background-origin','content-box','important');
        node.style.setProperty('background-position','0 0','important');
        node.style.setProperty('background-repeat','no-repeat','important');
        node.style.setProperty('background-size','100% 100%','important');
      } else if (node.localName === 'img') {
        node.removeAttribute('srcset');
        node.loading = 'eager';
        if (original.currentSrc) node.src = original.currentSrc;
      } else if (node.localName === 'input' && node.type !== 'file') {
        node.value = original.value;
        node.checked = original.checked;
      } else if (node.localName === 'textarea') node.value = original.value;
      else if (node.localName === 'select') node.selectedIndex = original.selectedIndex;
    }
    const left = scrollX, top = scrollY;
    await Promise.all(bitmaps);
    root.style.cssText += ';width:' + w + 'px!important;height:' + h +
      'px!important;contain:paint!important;overflow:hidden!important;';
    ctx.fillStyle = '#fff';
    ctx.fillRect(0,0,w,h);
    if (ctx.drawElementImage && image.requestPaint) {
      image.setAttribute('content','drawable');
      root.setAttribute('drawable','');
      image.style.cssText = 'all:initial!important;position:fixed!important;inset:0!important;opacity:.001!important;pointer-events:none!important;width:' + w + 'px!important;height:' + h + 'px!important';
      image.inert = true;
      image.append(root);
      document.body.append(image);
      try {
        root.scrollTo(left,top);
        for (const [node,x,y] of scrollers) node.scrollTo(x,y);
        await new Promise((resolve,reject) => {
          const timer = setTimeout(() => reject(Error('Нет кадра браузера')), 1500);
          image.onpaint = () => {
            clearTimeout(timer);
            try { ctx.drawElementImage(root,0,0,w,h); resolve(); }
            catch (e) { reject(e); }
          };
          image.requestPaint();
        });
        ctx.getImageData(0,0,1,1);
      } finally {
        image.onpaint = null;
        image.remove();
        root.remove();
      }
    } else {
      // Compatibility path for older engines. Freeze layout and the visible canvas pixels.
      notes.push('Совместимый снимок DOM. Внешние изображения и шрифты могут отличаться.');
      for (let i=0; i<copies.length; i++) {
        const node = copies[i];
        if (!root.contains(node) || !node.style) continue;
        const css = getComputedStyle(originals[i]);
        for (const key of css) {
          if (node.localName !== 'canvas' || !key.startsWith('background-'))
            node.style.setProperty(key,css.getPropertyValue(key));
        }
      }
      root.style.transform = 'translate(' + -left + 'px,' + -top + 'px)';
      const xml = new XMLSerializer().serializeToString(root);
      const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="' + w + '" height="' + h +
        '"><foreignObject width="100%" height="100%">' + xml + '</foreignObject></svg>';
      const img = new Image();
      img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
      await img.decode();
      ctx.drawImage(img,0,0);
    }
    if (w !== innerWidth || h !== innerHeight || left !== scrollX || top !== scrollY)
      throw Error('Во время снимка изменилось окно. Повтори screenshot.');
    return {image,width:w,height:h,left,top,boxes,labels,notes};
  }

  function empty(image, game=false) {
    const pixels = image.getContext('2d').getImageData(0,0,image.width,image.height).data;
    let different = 0;
    for (let i=0; i<pixels.length; i+=4) {
      if ((Math.abs(pixels[i]-pixels[0])+Math.abs(pixels[i+1]-pixels[1])+Math.abs(pixels[i+2]-pixels[2]) > 12)
          && ++different > (game ? pixels.length / 4000 : 16)) return false;
    }
    return true;
  }

  async function snapshot(canvases, notes) {
    last = null;
    for (const delay of [0,350,900]) {
      if (delay) await wait(delay);
      try {
        const shot = await paint(notes);
        if (!empty(shot.image, canvases.some(c => c.clientWidth*c.clientHeight > innerWidth*innerHeight*.25))) {
          last = shot;
          return shot.image;
        }
      } catch (e) {
        if (delay === 900) notes.push(String(e).slice(0,150));
      }
    }
    // A failed capture is never proof of a broken game.
    if (canvases.length) {
      const image = surface(innerWidth, innerHeight);
      const ctx = image.getContext('2d');
      const boxes = new WeakMap();
      for (const canvas of canvases) {
        const r = canvas.getBoundingClientRect();
        boxes.set(canvas,r);
        if (canvas.width && canvas.height) ctx.drawImage(canvas,r.left,r.top,r.width,r.height);
      }
      if (!empty(image)) {
        notes.push('Только canvas. Интерфейс и фон не захвачены, по их отсутствию нельзя судить об ошибках.');
        last = {image,width:innerWidth,height:innerHeight,left:scrollX,top:scrollY,boxes,labels:[],notes};
        return image;
      }
    }
    throw Error('Снимок недостоверен после трёх попыток. Это не доказывает сбой страницы. Не меняй код по пустому кадру. ' + warnings.join(' '));
  }

  function checkLayout() {
    const risks = [];
    if (document.documentElement.scrollWidth > innerWidth + 2)
      risks.push('Ширина документа ' + document.documentElement.scrollWidth + ' CSS px превышает ширину окна.');
    const nodes = document.querySelectorAll('button, label, p, h1, h2, h3, a, [role=button]');
    for (let i = 0; i < Math.min(nodes.length, 400) && risks.length < 3; i++) {
      const node = nodes[i];
      if (!node.clientWidth || !node.clientHeight || !node.textContent.trim()) continue;
      const style = getComputedStyle(node);
      if (style.visibility === 'hidden' || style.textOverflow === 'ellipsis') continue;
      if ((node.scrollWidth > node.clientWidth + 2 && /hidden|clip/.test(style.overflowX)) ||
          (node.scrollHeight > node.clientHeight + 2 && /hidden|clip/.test(style.overflowY)))
        risks.push('Возможно обрезан текст ' + node.localName + ' «' + node.textContent.trim().slice(0,36) + '».');
    }
    return risks.join(' ');
  }

  async function execute(cmd) {
    if (cmd.action === 'crop') return crop(cmd);
    if (last && !cmd.selector && ['click','drag','scroll'].includes(cmd.action) && cmd.x != null &&
        (last.width !== innerWidth || last.height !== innerHeight))
      throw Error('Размер страницы изменился. Сначала запроси screenshot и выбери новые координаты.');
    last = null;
    await interact(cmd);
    await Promise.race([document.fonts.ready, wait(1200)]);
    await wait(170);
    let track, spatial;
    try { track = window.__qwenTrack?.(); } catch { /* Not a Three.js scene. */ }
    try { spatial = window.__qwenSpatial?.(); } catch { /* Unsupported geometry. */ }
    function sample() {
      try { spatial?.sample(); } catch { spatial = null; }
    }
    await wait(280);
    await Promise.race([frame(), wait(500)]);
    sample();
    let diagnostics = '';
    try { diagnostics = track?.() || ''; } catch { /* Scene may have changed. */ }
    const canvases = [...document.querySelectorAll('canvas')].filter(c => c.clientWidth && c.clientHeight);
    const largest = canvases.slice().sort((a,b) => b.clientWidth*b.clientHeight - a.clientWidth*a.clientHeight)[0];
    const notes = [];
    let recording, contact;
    if (cmd.action === 'motion' || cmd.action === 'open') {
      const timer = spatial && setInterval(sample, 175);
      let finish;
      try { finish = window.__qwenContacts?.(surfaces.get(largest)); } catch { /* Optional. */ }
      try { recording = await motion(largest, cmd.action === 'motion', notes); }
      catch { notes.push('Запись не удалась. Проверь движение повторно.'); }
      finally {
        if (timer) clearInterval(timer);
        try { contact = finish?.(); } catch { /* Optional. */ }
      }
      if (!recording?.clip && cmd.action === 'motion') notes.push('Видео недоступно. Движение не подтверждено.');
    }
    const clip = recording?.clip;
    let risks = [contact?.risk && contact.text, checkLayout()].filter(Boolean).join('\n');
    try { risks = [spatial?.report(), risks].filter(Boolean).join('\n'); } catch { /* Optional. */ }
    const image = await snapshot(canvases, notes);
    let geometry = '';
    try { geometry = window.__qwenCheckBoxes?.(); } catch { /* Optional diagnostic. */ }
    const description = 'Страница ' + innerWidth + ' × ' + innerHeight + ' CSS px, DPR ' + devicePixelRatio +
      '. Снимок ' + image.width + ' × ' + image.height + '. Границы [x,y,to_x,to_y]: ' + last.labels.join(' ') +
      (clip ? '. Видео canvas.' : '.') + '\n' + diagnostics + '\n' + document.body.innerText.slice(0,1000);
    const movement = [recording?.report, !contact?.risk && contact?.text].filter(Boolean).join(' ');
    return {image:image.toDataURL(), width:image.width, height:image.height, clip, motion:movement,
      description, diagnostics, risks, warnings:[...new Set([...warnings, ...notes])], geometry};
  }

  addEventListener('message', async event => {
    if (event.source !== parent || !event.ports[0] || !event.data?.qwenTool) return;
    const port = event.ports[0];
    try { port.postMessage(await execute(event.data.qwenTool)); }
    catch (e) { port.postMessage({error:String(e).slice(0,300)}); }
    finally { port.close(); }
  });
}
