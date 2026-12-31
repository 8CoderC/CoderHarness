// Three.js 160 exposes scenes to devtools. Inspect boxes without replacing render or modifying the scene.
(() => {
  const tools = window.__THREE_DEVTOOLS__ ??= new EventTarget();
  const scenes = [];
  tools.addEventListener('observe', ({ detail }) => {
    if (detail?.isScene) {
      scenes.push(new WeakRef(detail));
      if (scenes.length > 8) scenes.shift();
    }
  });

  // Track world positions across a short fixed-camera interval. Model-forward depends on the asset.
  window.__qwenTrack = () => {
    const moving = [], materials = new Set();
    for (const ref of scenes) {
      ref.deref()?.traverseVisible(obj => {
        const mat = obj.material;
        if (mat?.transmission > 0 && materials.size < 4) materials.add(
          'transmission=' + mat.transmission + ', roughness=' + mat.roughness);
        if (moving.length >= 512 || !(obj.isGroup || obj.isMesh) || obj.isInstancedMesh) return;
        moving.push([obj, obj.matrixWorld.elements.slice()]);
      });
    }
    return () => {
      const bins = new Map();
      for (const [obj, m] of moving) {
        const n = obj.matrixWorld.elements;
        const dx = n[12]-m[12], dy = n[13]-m[13], dz = n[14]-m[14];
        const length = Math.hypot(dx,dy,dz);
        if (length < 0.001) continue;
        const dots = [0,4,8].map(k => (dx*m[k]+dy*m[k+1]+dz*m[k+2]) /
          (length * Math.hypot(m[k],m[k+1],m[k+2])));
        const axis = dots.map(Math.abs).indexOf(Math.max(...dots.map(Math.abs)));
        if (axis < 0 || Math.abs(dots[axis]) < 0.8) continue;
        const key = (obj.isGroup ? 'Group ' : 'Mesh ') + (dots[axis] > 0 ? '+' : '−') + 'XYZ'[axis];
        if (!bins.has(key)) bins.set(key, []);
        bins.get(key).push(obj.id);
      }
      const notes = [];
      if (bins.size) notes.push('Направление перемещения относительно локальных осей Three.js (совпадение >80%): ' +
        [...bins.entries()].sort((a,b) => b[1].length-a[1].length).slice(0,6)
          .map(([key,ids]) => key + ' × ' + ids.length + ' (пример #' + ids[0] + ')').join(', ') +
        '. Сверь с осью передней части в исходнике. Вложенные части могут двигаться вместе с родителем.');
      if (materials.size) notes.push('Преломляющие материалы: ' + [...materials].join('; ') +
        '. Сравни резкость за поверхностью и без неё, исключи нежелательное размытие.');
      return notes.join('\n');
    };
  };

  // Sample geometry only while the browser tool is observing the scene. World AABBs
  // are a broad phase only. Test actual points in the obstacle's local coordinates.
  function label(mesh) {
    return (mesh.name || mesh.parent?.name || mesh.geometry.type).slice(0, 40) + ' #' + mesh.id;
  }

  function inside(obstacle, point) {
    const { mesh, inverse, local } = obstacle;
    point.applyMatrix4(inverse);
    if (!local.containsPoint(point)) return false;
    if (mesh.geometry.type === 'BoxGeometry') return true;
    const p = mesh.geometry.parameters;
    if (mesh.geometry.type === 'SphereGeometry') return point.length() < p.radius * .98;
    // Inscribed radius of the polygonal cross-section, including tapered cylinders.
    const t = point.y / p.height + .5;
    const radius = (p.radiusBottom * (1-t) + p.radiusTop * t) * Math.cos(Math.PI / p.radialSegments);
    return Math.hypot(point.x, point.z) < radius * .98;
  }

  function obstacleFor(record) {
    const { mesh, size } = record;
    const { type, parameters: p } = mesh.geometry;
    if (mesh.material.transparent || mesh.material.transmission > 0 || mesh.material.wireframe) return false;
    if (type === 'BoxGeometry') return true;
    if (type === 'SphereGeometry') return p.phiLength >= Math.PI*2 && p.thetaLength >= Math.PI;
    return type === 'CylinderGeometry' && !p.openEnded && p.thetaLength >= Math.PI*2 &&
      Math.min(size.x, size.y, size.z) > 0;
  }

  function gapRisk(records) {
    // Compare wide horizontal layers only. A shelf or a bridge may be intentionally suspended.
    const layers = records.filter(({ mesh, size: s, changed }) => !changed &&
      ['BoxGeometry','PlaneGeometry'].includes(mesh.geometry.type) &&
      Math.min(s.x, s.z) > 0 && s.y < .24 * Math.min(s.x, s.z))
      .sort((a,b) => b.size.x*b.size.z - a.size.x*a.size.z).slice(0, 48);
    for (const a of layers) {
      if (a.mesh.material.transparent || a.mesh.material.transmission > 0) continue;
      const span = Math.min(a.size.x, a.size.z);
      let floor = null;
      for (const b of layers) {
        if (a === b || b.box.max.y > a.box.min.y + span*.0001) continue;
        if (['x','z'].some(k => Math.min(a.box.max[k], b.box.max[k]) -
            Math.max(a.box.min[k], b.box.min[k]) < a.size[k]*.8)) continue;
        if (!floor || b.box.max.y > floor.box.max.y) floor = b;
      }
      if (!floor) continue;
      const dy = a.box.min.y - floor.box.max.y;
      if (dy <= span*.001 || dy > span*.35) continue;
      return 'Возможный зазор по Y между ' + label(a.mesh) + ' и ' + label(floor.mesh) +
        ' ≈ ' + dy.toPrecision(3) + '. Проверь сбоку, есть ли опоры или заполнение между слоями.';
    }
    return '';
  }

  window.__qwenSpatial = () => {
    const groups = [];
    let remaining = 1400, vertices = 800000;
    for (const ref of scenes) {
      const records = [];
      ref.deref()?.traverseVisible(mesh => {
        const g = mesh.geometry, pos = g?.attributes?.position;
        if (!remaining || !mesh.isMesh || !pos || pos.count > vertices || mesh.isInstancedMesh ||
            mesh.isSkinnedMesh || mesh.material?.visible === false || mesh.material?.opacity < .1) return;
        vertices -= pos.count;
        remaining--;
        if (!g.boundingBox) g.computeBoundingBox();
        const start = mesh.matrixWorld.clone();
        const box = g.boundingBox.clone().applyMatrix4(start);
        if (box.isEmpty()) return;
        const size = box.getSize(mesh.position.clone());
        const record = { mesh, start, box, size, changed:false };
        if (obstacleFor(record)) {
          record.inverse = start.clone().invert();
          const dimensions = g.boundingBox.getSize(size.clone());
          record.local = g.boundingBox.clone().expandByVector(dimensions.multiplyScalar(-.01));
        }
        records.push(record);
      });
      if (records.length) groups.push(records);
    }
    if (!groups.length) return;
    const hits = new Map();
    let samples = 0;
    return {
      sample() {
        if (samples >= 18) return;
        samples++;
        let pairs = 0, probes = 0;
        for (const records of groups) {
          for (const r of records) {
            if (!r.mesh.matrixWorld.equals(r.start)) r.changed = true;
          }
          const solids = records.filter(r => !r.changed && r.inverse);
          for (const r of records) {
            if (!r.changed || !r.mesh.parent || r.mesh.material.transparent) continue;
            const { mesh, box } = r;
            const pos = mesh.geometry.attributes.position;
            box.copy(mesh.geometry.boundingBox).applyMatrix4(mesh.matrixWorld);
            const point = mesh.position.clone();
            for (const b of solids) {
              if (++pairs > 100000 || probes > 12000) return;
              if (!box.intersectsBox(b.box)) continue;
              const key = mesh.id + '/' + b.mesh.id;
              if (hits.size >= 256 && !hits.has(key)) continue;
              const step = Math.max(1, Math.ceil(pos.count / 48));
              for (let i = 0; i < pos.count; i += step) {
                probes++;
                point.fromBufferAttribute(pos, i).applyMatrix4(mesh.matrixWorld);
                if (!inside(b, point)) continue;
                const hit = hits.get(key) || { moving:mesh, solid:b, count:0,
                  xyz:point.applyMatrix4(b.start).toArray().map(v=>+v.toFixed(2)).join(', ') };
                hit.count++;
                hits.set(key, hit);
                break;
              }
            }
          }
        }
      },
      report() {
        const result = [];
        const hit = [...hits.values()].filter(h => !h.solid.changed).sort((a,b) => b.count-a.count)[0];
        if (hit) result.push('Риск пересечения. Вершина движущегося ' + label(hit.moving) +
          ' внутри неподвижного ' + label(hit.solid.mesh) + ' в ' + hit.count + ' из ' + samples +
          ' замеров, XYZ (' + hit.xyz + '). Проверь старт и траекторию с учётом размеров тела.');
        for (const records of groups) {
          const gap = gapRisk(records);
          if (gap) { result.push(gap); break; }
        }
        return result.join('\n');
      }
    };
  };

  window.__qwenCheckBoxes = () => {
    const axes = ['x', 'y', 'z'];
    let checked = 0, comparisons = 0, pairs = 0, example = '';
    for (const ref of scenes) {
      const planes = new Map();
      const scene = ref.deref();
      if (!scene) continue;
      const matrix = scene.matrixWorld.clone();
      scene.traverseVisible(mesh => {
        const g = mesh.geometry;
        if (!mesh.isMesh || g?.type !== 'BoxGeometry' || mesh.material?.polygonOffset ||
            mesh.material?.wireframe || mesh.material?.visible === false) return;
        if (!g.boundingBox) g.computeBoundingBox();
        const box = g.boundingBox.clone();
        const n = mesh.isInstancedMesh ? mesh.count : 1;
        for (let i = 0; i < n && checked < 30000; i++) {
          checked++;
          if (mesh.isInstancedMesh) {
            mesh.getMatrixAt(i, matrix);
            matrix.premultiply(mesh.matrixWorld);
          } else matrix.copy(mesh.matrixWorld);
          // A rotated bounding box can overlap even when the actual faces do not.
          const m = matrix.elements;
          if ([1, 2, 4, 6, 8, 9].some(k => Math.abs(m[k]) > 1e-7)) continue;
          box.copy(g.boundingBox).applyMatrix4(matrix);
          const id = '#' + mesh.id + (mesh.isInstancedMesh ? '[' + i + ']' : '');
          for (let j = 0; j < 3; j++) {
            const u = axes[(j + 1) % 3], v = axes[(j + 2) % 3];
            for (const side of ['min', 'max']) {
              // Opposite normals at a shared boundary are ordinary adjacent voxels.
              const plane = side + ' ' + axes[j] + '=' + (Math.round(box[side][axes[j]] * 1e5) / 1e5);
              if (!planes.has(plane)) planes.set(plane, []);
              planes.get(plane).push({ x: box.min[u], end: box.max[u], y: box.min[v], top: box.max[v], id });
            }
          }
        }
      });
      for (const [plane, faces] of planes) {
        if (faces.length < 2) continue;
        faces.sort((a, b) => a.x - b.x);
        for (let i = 0; i < faces.length && comparisons < 600000; i++) {
          const a = faces[i];
          for (let j = i + 1; j < faces.length && faces[j].x < a.end - 1e-5; j++) {
            const b = faces[j];
            comparisons++;
            if (Math.min(a.top, b.top) - Math.max(a.y, b.y) <= 1e-5) continue;
            pairs++;
            if (!example) {
              const j = axes.indexOf(plane.split(' ')[1][0]);
              const u = Math.max(a.x, b.x).toFixed(3), v = Math.max(a.y, b.y).toFixed(3);
              example = a.id + ' и ' + b.id + ' (' + plane + ', ' + axes[(j+1)%3] + '=' + u +
                ', ' + axes[(j+2)%3] + '=' + v + ')';
            }
          }
        }
        if (comparisons >= 600000) break;
      }
      if (comparisons >= 600000 || checked >= 30000) break;
    }
    return pairs ? 'Риск Z-fighting. Найдено пар перекрывающихся граней в одной плоскости — ' +
      pairs + '. Пример ' + example + '. Проверь с близких ракурсов. Часть граней может быть скрыта.' : '';
  };
})();

// Observe paths on one 2D surface only while recording. Approximate contact, not a physics engine.
window.__qwenContacts = function(ctx) {
  if (!ctx || !Object.isExtensible(ctx)) return;
  const methods = ['beginPath','moveTo','lineTo','closePath','arc'];
  if (methods.some(name => Object.hasOwn(ctx, name))) return;
  const native = Object.getPrototypeOf(ctx);
  const tracks = new Map(), circles = new Map();
  const size = Math.min(ctx.canvas.width,ctx.canvas.height);
  let path = [], polygon, last = 0, frames = 0;
  function point(x,y) {
    const m = ctx.getTransform();
    return [m.a*x+m.c*y+m.e, m.b*x+m.d*y+m.f];
  }
  const observe = {
    beginPath() { path = []; },
    moveTo(x,y) { path = [point(x,y)]; },
    lineTo(x,y) { if (path.length <= 16) path.push(point(x,y)); },
    closePath() {
      if (path.length < 3 || path.length > 16) return;
      const xs = path.map(p => p[0]), ys = path.map(p => p[1]);
      if (Math.min(Math.max(...xs)-Math.min(...xs),Math.max(...ys)-Math.min(...ys)) > size*.35)
        polygon = path.slice();
    },
    arc(x,y,r,a,b) {
      if (r < 3 || Math.abs(b-a) < 6.27 || circles.size >= 64) return;
      const m = ctx.getTransform();
      const radius = Math.round(r * Math.sqrt(Math.abs(m.a*m.d-m.b*m.c)));
      if (radius < size*.009 || radius > size*.12) return;
      // Multiple circles of equal size cannot be associated safely across frames.
      circles.set(radius, circles.has(radius) ? null : point(x,y));
    },
  };
  const hooks = {};
  for (const name of methods) ctx[name] = hooks[name] = function(...args) {
    const result = native[name].apply(this,args);
    if (this === ctx) {
      try { observe[name](...args); } catch { /* Never interrupt the page's render loop. */ }
    }
    return result;
  };
  function sample(time) {
    if (polygon && time-last >= 50) {
      frames++;
      for (const [r, center] of circles) {
        if (!center) continue;
        const [x,y] = center;
        let distance = Infinity, inside = false;
        polygon.forEach(([a,b], i) => {
          const [c,d] = polygon[(i+1)%polygon.length];
          const u = c-a, v = d-b;
          const t = Math.max(0, Math.min(1, ((x-a)*u+(y-b)*v)/(u*u+v*v || 1)));
          distance = Math.min(distance,Math.hypot(x-a-t*u,y-b-t*v));
          if ((b>y)!==(d>y) && x < a+(y-b)*u/v) inside = !inside;
        });
        if (!inside) continue;
        const gap = distance-r;
        const track = tracks.get(r) || {n:0, near:0, longest:0, start:0, maxGap:0};
        track.n++;
        track.maxGap = Math.max(track.maxGap,gap);
        if (Math.abs(gap) < Math.max(2,r*.12)) {
          track.near++;
          if (time-track.last > 180 || !track.start) track.start = time;
          track.longest = Math.max(track.longest,time-track.start);
          track.last = time;
        } else track.start = 0;
        tracks.set(r,track);
      }
      last = time;
    }
    circles.clear();
    polygon = null;
    id = requestAnimationFrame(sample);
  }
  let id = requestAnimationFrame(sample);
  return () => {
    cancelAnimationFrame(id);
    for (const name of methods) if (ctx[name] === hooks[name]) delete ctx[name];
    const reports = [];
    for (const [r,t] of tracks) {
      if (t.n < Math.max(15,frames*.55) || !t.near) continue;
      const risk = t.longest >= 900 || t.near > t.n*.7;
      reports.push({risk, text:(risk ? 'Возможное залипание или качение. ' : '') +
        'Круг R≈' + r + ' px вблизи грани в ' + t.near + ' из ' + t.n + ' замеров, подряд до ' +
        (t.longest/1000).toFixed(2) + ' с, максимальный зазор ≈' + Math.round(t.maxGap) + ' px.'});
    }
    return reports.sort((a,b)=>Number(b.risk)-Number(a.risk))[0];
  };
};
