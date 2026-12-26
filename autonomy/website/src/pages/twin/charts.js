/* One color, one meaning: orange is the real car, blue is the twin, gray is a reference model or a single run. */
const small = w => 270;

chart('budget', (el, data) => {
  const kind = n => /^pay/.test(n) ? 3 : /^sh_/.test(n) ? 2 : /^(f\d|ia)/.test(n) ? 1 : 0, K = [['b', 'Suspension and mounts'], ['d', 'Frame and attenuator'], ['c', 'Bodywork panels'], ['a', 'Payload core']];
  const bin = {};
  for (const n of data.nodes) { const k = Math.round(n[4] / 50) * 50; (bin[k] = bin[k] || [0, 0, 0, 0])[kind(n[0])]++; }
  el.append(legend(K));
  plot(el, w => w < 520 ? 300 : 320, (v, w, H) => {
    const L = 34, R = w - 12, T = 34, B = H - 48, x = lin(2100, 4100, L, R), y = lin(0, 60, B, T), bw = x(2150) - x(2100) - 2, tight = w < 520;
    for (const q of [0, 20, 40, 60]) v.append(s('line', { x1: L, x2: R, y1: y(q), y2: y(q), stroke: css('--rule') }), s('text', { x: L - 8, y: y(q) + 5, 'text-anchor': 'end' }, String(q)));
    for (const q of tight ? [2500, 3000, 3500, 4000] : [2250, 2500, 2750, 3000, 3250, 3500, 3750, 4000]) v.append(s('text', { x: x(q), y: B + 20, 'text-anchor': 'middle' }, fmt(q)));
    v.append(s('text', { x: 0, y: 14 }, 'Nodes'), s('text', { x: R, y: B + 42, 'text-anchor': 'end' }, 'Node rate \u221a(\u03a3k/m) (rad/s)'));
    for (const [k, c] of Object.entries(bin)) {
      let base = 0;
      c.forEach((m, i) => { if (!m) return; v.append(s('rect', { x: x(+k) - bw / 2, width: bw, y: y(base + m), height: y(base) - y(base + m), fill: ink(K[i][0]), stroke: css('--paper'), 'stroke-width': 1, 'data-tip': `${m} nodes at ${fmt(+k)} rad/s\n${K[i][1]}` })); base += m; });
    }
    for (const [q, text] of [[3527, tight ? 'budget' : 'node budget, 3,500'], [4000, tight ? 'limit' : 'explicit limit, 4,000']]) v.append(s('line', { x1: x(q), x2: x(q), y1: T, y2: B, stroke: css('--ink-2'), 'stroke-dasharray': '5 4' }), s('text', { x: x(q) + (q < 3600 ? 7 : -7), y: q < 3600 ? T + 14 : T + 38, 'text-anchor': q < 3600 ? 'start' : 'end' }, text));
  });
  dataTable(el, ['Node rate (rad/s)', ...K.map(k => k[1])], Object.entries(bin).sort((p, q) => p[0] - q[0]).map(([k, c]) => [+k, ...c]));
});

/* One picture over another with a handle between them. */
chart('wipe', el => {
  const A = h('img', { class: 'pic', src: el.dataset.a, width: 2000, height: 1125, alt: el.dataset.altA }), Z = h('img', { class: 'pic', src: el.dataset.b, width: 2000, height: 1125, alt: el.dataset.altB });
  const line = h('div'), knob = h('div', { 'aria-hidden': 'true' }), r = h('input', { type: 'range', min: 0, max: 100, step: .5, value: 46, 'aria-label': 'Move between the body and the physics model' }), box = h('div', {}, A, Z, line, r);
  box.style.cssText = 'position:relative;border-radius:5px;overflow:hidden;line-height:0';
  A.style.cssText = 'width:100%;height:auto'; Z.style.cssText = 'position:absolute;inset:0;width:100%;height:100%';
  line.style.cssText = 'position:absolute;top:0;bottom:0;width:2px;margin-left:-1px;background:#fff;pointer-events:none';
  knob.style.cssText = 'position:absolute;top:50%;left:50%;width:44px;height:44px;margin:-22px 0 0 -22px;border-radius:50%;background:#fff;box-shadow:0 2px 10px rgba(0,0,0,.45);display:grid;place-items:center';
  const ic = s('svg', { width: 24, height: 24, viewBox: '0 0 24 24' }); ic.append(s('path', { d: 'M9 6L3 12L9 18M15 6L21 12L15 18', fill: 'none', stroke: '#0e141c', 'stroke-width': 2.4, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' })); knob.append(ic); line.append(knob);
  r.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;margin:0;opacity:0;cursor:ew-resize;touch-action:pan-y';
  const go = () => { Z.style.clipPath = `inset(0 0 0 ${r.value}%)`; line.style.left = r.value + '%'; };
  r.addEventListener('input', go); r.addEventListener('focus', () => { knob.style.outline = '3px solid #4fb3e6'; }); r.addEventListener('blur', () => { knob.style.outline = 'none'; });
  go(); el.append(box);
});

const tire = l => (el, data) => xy(el, {
  title: `${fmt(l)} N wheel load`, height: small,
  x: { label: 'Slip angle (deg)', min: 0, max: 12.4, ticks: [0, 4, 8, 12] }, y: { label: 'Lateral force (% of the fit\'s peak)', min: 0, max: 115, ticks: [0, 25, 50, 75, 100] },
  series: [{ name: 'PAC2002 fit', color: 'm', dots: false, points: [] }, { color: 'mute', width: 6, dots: false, points: data.tire[l].pac }, { name: 'Twin', color: 'a', line: false, dots: true, r: 4, points: data.tire[l].twin }],
  table: { head: ['Slip angle (deg)', 'Twin (% of the peak of the fit)'], rows: data.tire[l].twin },
});
chart('tire300', tire(300));
chart('tire650', tire(650));
chart('tire1100', tire(1100));

chart('pitch', (el, data) => xy(el, {
  title: 'Pitch per g of longitudinal acceleration', height: small,
  x: { label: 'Frequency (Hz)', min: .4, max: 8, ticks: [1, 2, 3, 4, 5, 6, 7, 8] }, y: { label: 'Gain (deg/g)', min: 0, max: 2.4 },
  series: [{ name: 'Car, onboard IMU', color: 'b', line: false, dots: true, r: 4, points: data.pitch.car.map(p => ({ x: p[0], y: p[1], tip: `Car: ${fmt(p[1], 2)} deg/g at ${fmt(p[0], 2)} Hz\ncoherence ${fmt(p[2], 2)}` })) },
    { name: 'Twin', color: 'a', dots: false, width: 2.5, points: data.pitch.twin }],
  table: null,
}));
chart('trim', (el, data) => xy(el, {
  title: 'Peak gain against the damper scale', height: small,
  x: { label: 'Scale on the damper curve', min: .97, max: 1.33, ticks: [1, 1.1, 1.2, 1.3], fmt: v => v.toFixed(1) }, y: { label: 'Peak gain (deg/g)', min: 1, max: 2.4 },
  refs: [{ y: 1.85, text: 'car: 1.85' }],
  series: [{ color: 'a', points: data.pitch.sweep }],
}));

chart('steer', (el, data) => {
  const S = data.steer, fold = p => ({ x: Math.abs(p[0]), y: Math.abs(p[1]), lo: Math.min(Math.abs(p[2]), Math.abs(p[3])), hi: Math.max(Math.abs(p[2]), Math.abs(p[3])) });
  xy(el, {
    title: 'Steering at walking pace', height: w => w < 360 ? 300 : 330,
    x: { label: 'Handwheel angle (deg)', min: 0, max: 125, ticks: [0, 30, 60, 90, 120] }, y: { label: 'Mean front wheel angle (deg)', min: 0, max: 33 },
    series: [{ name: 'Geometry, no tire slip', color: 'm', dots: false, points: [] }, { color: 'mute', dots: false, width: 5, points: S.fit.map(p => [p[0], p[2]]) },
      { name: 'Car, 95% interval', color: 'b', line: false, dots: true, r: 4, points: S.car.map(fold).sort((a, b) => a.x - b.x) },
      { name: 'Twin, 2 and 3 m/s', color: 'a', line: false, dots: true, r: 5, points: S.twin.map(p => [p[0], p[1]]) }],
    table: null,
  });
});
chart('gradient', el => {
  const rows = [['Car, all 1,965 samples', 22.8, 22.0, 23.9, 'b'], ['Car, motor torque under 40 N\u00b7m', 23.7, 22.5, 25.5, 'b'], ['Car, under 6 m/s\u00b2', 22.2, 21.0, 23.3, 'b'], ['Car, 10 to 20 m/s only', 21.4, 18.1, 27.4, 'b'], ['Twin', 34.3, null, null, 'a'], ['BobSim, rigid steering', 17.4, null, null, 'm']];
  el.append(h('p', { class: 'ct' }, 'Handwheel gradient at 15 m/s'), h('style', {}, '[data-chart=gradient] svg text.s{paint-order:stroke;stroke:var(--paper);stroke-width:5px;stroke-linejoin:round}'));
  plot(el, rows.length * 46 + 50, (v, w, H) => {
    const R = w - 14, B = H - 48, x = lin(14, 37, 8, R);
    for (const t of [15, 20, 25, 30, 35]) v.append(s('line', { x1: x(t), x2: x(t), y1: 0, y2: B, stroke: css('--rule') }), s('text', { x: x(t), y: B + 20, 'text-anchor': 'middle' }, String(t)));
    v.append(s('text', { x: R, y: B + 42, 'text-anchor': 'end' }, 'Handwheel angle per lateral g (deg/g)'));
    rows.forEach((r, i) => {
      const y = i * 46 + 32;
      v.append(s('text', { x: 0, y: y - 13, class: 's' }, r[0]));
      if (r[2]) v.append(s('line', { x1: x(r[2]), x2: x(r[3]), y1: y, y2: y, stroke: ink(r[4]), 'stroke-width': 7, opacity: .35, 'stroke-linecap': 'round' }));
      v.append(s('circle', { cx: x(r[1]), cy: y, r: 5.5, fill: ink(r[4]), 'data-tip': `${r[1]} deg/g${r[2] ? `\n95%: ${r[2].toFixed(1)} to ${r[3].toFixed(1)}` : ''}\n${r[0]}` }));
    });
  });
  dataTable(el, ['Case', 'deg/g', '95% low', '95% high'], rows.map(r => [r[0], r[1], r[2] ?? '', r[3] ?? '']));
});

chart('gap', (el, data) => {
  const g = data.gaps, at = [10, 20, 30];
  el.append(h('style', {}, '[data-chart=gap] svg text.s{paint-order:stroke;stroke:var(--paper);stroke-width:5px;stroke-linejoin:round}'));
  xy(el, {
    height: w => w < 520 ? 300 : 340,
    x: { label: 'Time since the start of the window (s)', min: 0, max: 3, ticks: [0, .5, 1, 1.5, 2, 2.5, 3] }, y: { label: 'Distance between the twin and the car (m)', min: 0, max: 10, ticks: [0, 2, 4, 6, 8, 10] },
    series: [{ name: 'One window', color: 'm', dots: false, points: [] }, ...g.w.map(q => ({ color: 'mute', width: 1.75, dots: false, points: q.map((v, k) => [g.t[k], v]) })),
      { name: 'Median of 15 windows', color: 'a', width: 3.5, dots: false, points: g.med.map((v, k) => [g.t[k], v]) },
      { color: 'a', line: false, dots: true, r: 6, points: at.map(k => ({ x: g.t[k], y: g.med[k], tip: `Median ${fmt(g.med[k], 2)} m\nafter ${g.t[k]} s` })) }],
    notes: at.map(k => ({ x: g.t[k], y: g.med[k], text: fmt(g.med[k], 2) + ' m', dx: k === 30 ? -10 : 0, dy: -14, anchor: k === 30 ? 'end' : 'middle' })),
    table: { head: ['Time (s)', 'Median (m)'], rows: g.t.map((t, k) => [t, g.med[k]]).filter((_, k) => k % 5 === 0) },
  });
});
const track = key => (el, data) => {
    const w0 = data.window[key], all = [...w0.real, ...w0.twin], ex = i => [Math.min(...all.map(p => p[i])), Math.max(...all.map(p => p[i]))], [x0, x1] = ex(0), [y0, y1] = ex(1);
    el.append(h('p', { class: 'ct' }, `Path from ${fmt(w0.vr[0][1], 1)} m/s`), legend([['b', 'Car', 'ln'], ['a', 'Twin', 'ln']]));
    plot(el, 210, (v, w, H) => {
      const k = Math.min((w - 20) / Math.max(x1 - x0, 1), (H - 44) / Math.max(y1 - y0, 6)), cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
      const X = p => w / 2 + (p[0] - cx) * k, Y = p => (H - 30) / 2 + 4 - (p[1] - cy) * k;
      for (const [q, c, wd] of [[w0.real, 'b', 3], [w0.twin, 'a', 2.5]]) {
        v.append(path(q.map(p => [X(p), Y(p)]), ink(c), wd));
        for (const i of [20, 40, 60]) if (q[i]) v.append(s('circle', { cx: X(q[i]), cy: Y(q[i]), r: 5, fill: ink(c), stroke: css('--paper'), 'stroke-width': 1.5, 'data-tip': `${c === 'b' ? 'Car' : 'Twin'} after ${i / 20} s` }));
      }
      v.append(s('path', { d: `M4 ${H - 10}h${10 * k}`, stroke: css('--ink-2'), 'stroke-width': 2 }), s('text', { x: 10 * k + 12, y: H - 5 }, '10 m'));
    });
};
const yawRate = key => (el, data) => xy(el, {
    height: 200, x: { label: 'Time (s)', min: 0, max: 3, ticks: [0, 1, 2, 3] }, y: { label: 'Yaw rate (rad/s)', min: -2.6, max: 2.6, ticks: [-2, -1, 0, 1, 2] },
    series: [{ color: 'b', width: 3, dots: false, points: data.window[key].yr }, { color: 'a', width: 2.5, dots: false, points: data.window[key].yt }], table: null,
});
chart('path-p1', track('w0157.56'));
chart('path-p2', track('w0162.04'));
chart('path-p3', track('w0127.74'));
chart('yaw-p1', yawRate('w0157.56'));
chart('yaw-p2', yawRate('w0162.04'));
chart('yaw-p3', yawRate('w0127.74'));

chart('pulse', (el, data) => {
  const P = data.pulse, L = [['crash-wall-30mps', 'b'], ['crash-wall-20mps', 'c'], ['crash-wall-10mps', 'd'], ['crash-ia-7mps', 'a']];
  xy(el, {
    x: { label: 'Time after contact (ms)', min: -5, max: 60, ticks: [0, 10, 20, 30, 40, 50, 60] }, y: { label: 'Deceleration of the chassis (g)', min: 0, max: 130, ticks: [0, 20, 40, 60, 80, 100, 120] },
    series: L.map(([k, c]) => ({ name: `${fmt(P[k].speed_in_mps, 1)} m/s, ${fmt(P[k].crush_m, 2)} m crush`, color: c, dots: false, width: 2.5, points: P[k].t.map((t, i) => [t, P[k].g[i]]).filter(p => p[0] >= -5 && p[0] <= 60) })),
    table: { head: ['Impact speed (m/s)', 'Peak (g)', 'Mean (g)', 'Crush (m)', 'Rebound'], rows: L.map(([k]) => [P[k].speed_in_mps, P[k].peak_g, P[k].mean_g, P[k].crush_m, P[k].rebound]) },
  });
});

/* The whole node and beam model on a canvas: drag to turn it, switch between rest and the state after the wall. */
chart('model', (el, data) => {
  const D = data.crash, n = D.p0.length / 3, B = D.b.length / 4, C = [0, .5, .37], COL = ['#dfe6ea', '#ff9d5c', '#7fb8ee', '#a893dc', '#8a97a0'], BENT = '#ffe04d';
  let yaw = -2.42, tilt = .33, mix = 0, goal = 0;
  const cv = h('canvas', { role: 'img', tabindex: 0, 'aria-label': el.dataset.alt || '' }), box = h('div', { class: 'plate dark' }), btn = [];
  cv.style.cssText = 'display:block;width:100%;touch-action:pan-y;cursor:grab';
  const bar = h('div'); bar.style.cssText = 'display:flex;flex-wrap:wrap;gap:10px;padding:16px 16px 0';
  ['At rest', 'After the wall'].forEach((t, i) => {
    const b = h('button', { type: 'button' }, t);
    b.style.cssText = 'font:600 16px var(--sans);min-height:44px;padding:0 18px;border-radius:4px;cursor:pointer;border:1px solid #5b7280';
    b.addEventListener('click', () => { goal = i; look(); run(); });
    btn.push(b); bar.append(b);
  });
  const look = () => btn.forEach((b, i) => { const on = i === goal; b.setAttribute('aria-pressed', String(on)); b.style.background = on ? '#dfe6ea' : 'transparent'; b.style.color = on ? '#0e141c' : '#dfe6ea'; });
  const key = h('ul', { class: 'legend' }); const foot = h('div', {}, key); foot.style.cssText = 'padding:4px 16px 6px;color:#dfe6ea';
  for (const [c, t] of [[COL[0], 'Frame tubes'], [COL[1], 'Suspension'], [COL[2], 'Tires'], [COL[3], 'Bodywork panels'], [BENT, 'Bent by the crash']]) { const i = h('i', { class: 'ln' }); i.style.background = c; key.append(h('li', {}, i, t)); }
  box.append(bar, cv, foot); el.append(box); look();
  const far = Array.from({ length: n }, (_, i) => Math.hypot(...[0, 1, 2].map(k => D.p1[3 * i + k] - D.p0[3 * i + k])) > 900);
  const draw = () => {
    const w = cv.clientWidth; if (!w) return;
    const H = Math.round(Math.min(520, Math.max(250, w * .52))), r = devicePixelRatio || 1;
    cv.width = w * r; cv.height = H * r; cv.style.height = H + 'px';
    const g = cv.getContext('2d'); g.scale(r, r); g.lineCap = 'round';
    const cy = Math.cos(yaw), sy = Math.sin(yaw), ct = Math.cos(tilt), st = Math.sin(tilt), k = Math.min(w / 3.4, H / 1.86), P = new Float32Array(n * 2), thin = Math.min(1, w / 700);
    for (let i = 0; i < n; i++) {
      const m = far[i] ? 0 : mix, q = [0, 1, 2].map(j => (D.p0[3 * i + j] * (1 - m) + D.p1[3 * i + j] * m) / 1000 - C[j]);
      const a = q[0] * cy - q[1] * sy, b = q[0] * sy + q[1] * cy, f = 8 / (8 + b * ct - q[2] * st);
      P[2 * i] = w / 2 + a * k * f; P[2 * i + 1] = H / 2 - (q[2] * ct + b * st) * k * f;
    }
    const stroke = (col, wd, al, pick) => {
      if (al <= 0) return;
      g.strokeStyle = col; g.lineWidth = wd; g.globalAlpha = al; g.beginPath();
      for (let i = 0; i < B; i++) if (pick(D.b[4 * i + 2], D.b[4 * i + 3], far[D.b[4 * i]] || far[D.b[4 * i + 1]])) { const a = 2 * D.b[4 * i], b = 2 * D.b[4 * i + 1]; g.moveTo(P[a], P[a + 1]); g.lineTo(P[b], P[b + 1]); }
      g.stroke();
    };
    const wd = [3, 3, .9, .8, .5].map(v => Math.max(.5, v * thin)), al = [1, 1, .75, .55, .32];
    for (const cls of [4, 3, 2, 0, 1]) {
      stroke(COL[cls], wd[cls], al[cls], (c, q, off) => c === cls && q !== 1 && !off);
      stroke(COL[cls], wd[cls], al[cls] * (1 - mix), (c, q, off) => c === cls && (q === 1 || off));
    }
    stroke(BENT, 3.4 * thin, mix, (c, q, off) => q === 2 && !off);
    g.globalAlpha = 1;
  };
  const run = () => { if (calm.matches) { mix = goal; return draw(); } const step = () => { mix += Math.sign(goal - mix) * Math.min(.05, Math.abs(goal - mix)); draw(); if (mix !== goal) requestAnimationFrame(step); }; requestAnimationFrame(step); };
  let at = null;
  cv.addEventListener('pointerdown', e => { at = [e.clientX, e.clientY]; cv.setPointerCapture(e.pointerId); });
  cv.addEventListener('pointermove', e => { if (!at) return; yaw += (e.clientX - at[0]) * .009; if (e.pointerType === 'mouse') tilt = Math.max(-.1, Math.min(1.45, tilt + (e.clientY - at[1]) * .007)); at = [e.clientX, e.clientY]; draw(); });
  for (const t of ['pointerup', 'pointercancel']) cv.addEventListener(t, () => { at = null; });
  cv.addEventListener('keydown', e => { const d = { ArrowLeft: [-.12, 0], ArrowRight: [.12, 0], ArrowUp: [0, .08], ArrowDown: [0, -.08] }[e.key]; if (!d) return; e.preventDefault(); yaw += d[0]; tilt = Math.max(-.1, Math.min(1.45, tilt + d[1])); draw(); });
  redraws.push(draw); new ResizeObserver(draw).observe(box); draw();
});
