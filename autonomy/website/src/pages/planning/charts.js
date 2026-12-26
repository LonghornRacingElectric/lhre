document.head.append(h('style', {}, '.f-mute{background:var(--mute)}')); // the light grey as a series colour: 'mute'
/* A plan view with equal axes. draw(svg, x, y, k): x and y map metres to pixels, k is pixels per metre. */
function plan(el, o, draw) {
  const [x0, x1, y0, y1] = o.box, pad = o.pad || 14;
  if (o.title) el.append(h('p', { class: 'ct' }, o.title));
  if (o.legend) el.append(legend(o.legend));
  plot(el, w => Math.min(o.max || 520, Math.round((w - 2 * pad) * (y1 - y0) / (x1 - x0) + 2 * pad + (o.foot || 0))), (v, w, H) => {
    v.style.overflow = 'hidden';
    const k = Math.min((w - 2 * pad) / (x1 - x0), (H - 2 * pad - (o.foot || 0)) / (y1 - y0)), ox = (w - k * (x1 - x0)) / 2;
    const x = m => ox + (m - x0) * k, y = m => pad + (y1 - m) * k;
    draw(v, x, y, k, w, H);
    if (o.bar) {
      const bx = pad, by = H - 10;
      v.append(s('path', { d: `M${bx} ${by - 4}V${by}H${bx + o.bar * k}V${by - 4}`, fill: 'none', stroke: css('--ink-2') }), s('text', { x: bx + o.bar * k + 8, y: by + 1 }, o.bar + ' m' + (o.barText || '')));
    }
  });
}

const cone = (v, x, y, c, r = 3) => v.append(s('circle', { cx: x, cy: y, r, fill: css({ b: '--cone-l', y: '--cone-r', o: '--cone-o', u: '--ink-2' }[c]) }));
/* the car as a triangle at its rear axle, len in pixels */
const car = (v, x, y, yaw, len = 13) => { const c = Math.cos(yaw), q = Math.sin(yaw), p = (a, b) => `${(x + a * c - b * q).toFixed(1)} ${(y - a * q - b * c).toFixed(1)}`; v.append(s('path', { d: `M${p(len, 0)}L${p(-len * .35, len * .42)}L${p(-len * .35, -len * .42)}Z`, fill: css('--ink'), stroke: css('--paper'), 'stroke-width': 1.5 })); };

chart('tri', (el, data) => {
  const d = data.tri, X = d.p.map(p => p[0]), Y = d.p.map(p => p[1]);
  plan(el, { box: [Math.min(...X) - 1.5, Math.max(...X) + 1.5, Math.min(...Y) - 1.5, Math.max(...Y) + 1.5], bar: 10, foot: 28, max: 640,
    legend: [['mute', 'Rejected edge', 'ln'], ['b', 'Edge that qualifies as a gate', 'ln'], ['a', 'Published path', 'ln']] }, (v, x, y) => {
    for (const [i, j, k] of d.e) if (k < 2) v.append(s('line', { x1: x(X[i]), y1: y(Y[i]), x2: x(X[j]), y2: y(Y[j]), stroke: css('--mute'), 'stroke-width': .8 }));
    for (const [i, j, k] of d.e) if (k >= 2) v.append(s('line', { x1: x(X[i]), y1: y(Y[i]), x2: x(X[j]), y2: y(Y[j]), stroke: ink('b'), 'stroke-width': 1.3 }));
    d.p.forEach((p, i) => cone(v, x(p[0]), y(p[1]), d.c[i], 3.2));
    v.append(path([d.car, ...d.path].map(p => [x(p[0]), y(p[1])]), ink('a'), 3));
    d.path.forEach(p => v.append(s('circle', { cx: x(p[0]), cy: y(p[1]), r: 2.6, fill: ink('a'), stroke: css('--paper'), 'stroke-width': 1 })));
    car(v, x(d.car[0]), y(d.car[1]), d.car[2]);
  });
});

const fsg = (key, title) => (el, data) => {
  const d = data.fsg, X = d.p.map(p => p[0]), Y = d.p.map(p => p[1]);
  plan(el, { title, box: [Math.min(...X) - 1, Math.max(...X) + 1, Math.min(...Y) - 1, Math.max(...Y) + 1], bar: 5, foot: 28, max: 460 }, (v, x, y) => {
    for (const [i, j, k] of d.e) v.append(s('line', { x1: x(X[i]), y1: y(Y[i]), x2: x(X[j]), y2: y(Y[j]), stroke: k === 0 ? css('--rule') : k === 1 ? ink('c') : ink('b'), 'stroke-width': k ? 1.4 : .8, 'stroke-dasharray': k === 1 ? '4 3' : null }));
    d.p.forEach(p => cone(v, x(p[0]), y(p[1]), 'u', 3.4));
    v.append(path(d[key].map(p => [x(p[0]), y(p[1])]), ink('a'), 3.2));
    car(v, x(d.car[0]), y(d.car[1]), d.car[2], 15);
  });
};
chart('fsgold', fsg('old', 'Cost and sector alone'));
chart('fsgnew', fsg('new', 'With the pair rules'));

/* One course that stopped or threw off the car: both paths from the same place. */
const failed = (name, title) => (el, data) => {
  const d = data.cases.find(c => c.name === name);
  plan(el, { title, box: d.box, bar: 5, foot: 28, max: 440 }, (v, x, y) => {
    d.cones.forEach(([a, b, c]) => cone(v, x(a), y(b), c, c === 'o' ? 5.5 : 4));
    v.append(path(d.new.map(p => [x(p[0]), y(p[1])]), ink('a'), 3), path(d.old.map(p => [x(p[0]), y(p[1])]), ink('b'), 3, '6 4'));
    const [a, b] = d.old.at(-1), q = 6;
    v.append(s('path', { d: `M${x(a) - q} ${y(b) - q}l${2 * q} ${2 * q}m0 ${-2 * q}l${-2 * q} ${2 * q}`, stroke: ink('b'), 'stroke-width': 2.5, fill: 'none' }));
    car(v, x(d.car[0]), y(d.car[1]), d.car[2], 13);
  });
};
chart('casegate', failed('gate', 'Start gate'));
chart('casestagger', failed('stagger', 'Cones not side by side'));
chart('casehairpin', failed('hairpin', 'Hairpin'));

chart('geom', (el, data) => {
  const d = data.geom, [cx, cy, th] = d.car, dx = d.goal[0] - cx, dy = d.goal[1] - cy, yl = -dx * Math.sin(th) + dy * Math.cos(th), L = Math.hypot(dx, dy), R = L * L / (2 * yl);
  const ox = cx - R * Math.sin(th), oy = cy + R * Math.cos(th), wb = 1.5494;
  plan(el, { box: [-48, -36.4, -15.4, -2.9], bar: 2, foot: 26, max: 470 }, (v, x, y, k) => {
    for (const p of d.l) cone(v, x(p[0]), y(p[1]), 'b', 4); for (const p of d.r) cone(v, x(p[0]), y(p[1]), 'y', 4);
    v.append(path(d.path.map(p => [x(p[0]), y(p[1])]), ink('mute'), 1.6)); d.path.forEach(p => v.append(s('circle', { cx: x(p[0]), cy: y(p[1]), r: 2.6, fill: ink('mute') })));
    v.append(s('circle', { cx: x(cx), cy: y(cy), r: L * k, fill: 'none', stroke: css('--ink-2'), 'stroke-dasharray': '3 5' }));
    const arc = []; const a0 = Math.atan2(cy - oy, cx - ox); for (let a = 0; a <= 1.5; a += .05) arc.push([x(ox + R * Math.cos(a0 + a)), y(oy + R * Math.sin(a0 + a))]);
    v.append(path(arc, ink('a'), 2.6));
    v.append(path([[x(ox), y(oy)], [x(cx), y(cy)]], css('--ink-2'), 1.2, '5 4'), path([[x(cx), y(cy)], [x(d.goal[0]), y(d.goal[1])]], ink('b'), 1.8));
    v.append(path([[x(cx), y(cy)], [x(cx + wb * Math.cos(th)), y(cy + wb * Math.sin(th))]], css('--ink'), 4));
    const fx = cx + wb * Math.cos(th), fy = cy + wb * Math.sin(th), f = th + d.steer;
    v.append(path([[x(fx - .32 * Math.cos(f)), y(fy - .32 * Math.sin(f))], [x(fx + .32 * Math.cos(f)), y(fy + .32 * Math.sin(f))]], css('--ink'), 7));
    v.append(path([[x(cx - .32 * Math.cos(th)), y(cy - .32 * Math.sin(th))], [x(cx + .32 * Math.cos(th)), y(cy + .32 * Math.sin(th))]], css('--ink'), 7));
    v.append(s('circle', { cx: x(d.goal[0]), cy: y(d.goal[1]), r: 6, fill: ink('b'), stroke: css('--paper'), 'stroke-width': 2 }), s('circle', { cx: x(ox), cy: y(oy), r: 3.5, fill: css('--ink-2') }));
    v.append(s('text', { x: x(d.goal[0]) + 12, y: y(d.goal[1]) + 16, class: 's' }, 'goal'), s('text', { x: x((ox + cx) / 2) + 8, y: y((oy + cy) / 2) + 6, class: 's' }, `R = ${R.toFixed(2)} m`));
  });
});

chart('reach', (el, data) => xy(el, {
  title: 'Reach of the outermost corner', height: 330, x: { label: 'Gain of the lookahead law (m²)', min: 0, max: 14.5, ticks: [0, 3, 6, 9, 12] }, y: { label: 'Distance from the centerline (m)', min: 1.2, max: 1.85, ticks: [1.2, 1.4, 1.6, 1.8] },
  refs: [{ y: 1.5, text: 'lane edge, 1.5 m' }], series: [['Goal on the next vertex', 'b', 'old'], ['Exact goal', 'a', 'out']].map(([name, color, key]) => ({ name, color, points: data.look.sweep.map(r => ({ x: r.gain, y: r[key], tip: `${r[key].toFixed(2)} m\ngain ${r.gain}, lookahead ${r.ld.toFixed(2)} m in the turn` })), dots: true })),
  notes: [{ x: 3, y: data.look.sweep[3].old, dx: 9, dy: -7, text: 'first version, 1.66 m' }, { x: 9, y: data.look.sweep[9].out, dx: -16, dy: 34, text: 'now, 1.35 m' }], table: null,
}));
chart('exit', (el, data) => {
  const d = data.look;
  plan(el, { title: 'Path of the rear axle', box: [32.4, 47.4, -6.9, 6.9], bar: 3, foot: 26, max: 372, legend: [['b', 'Gain 3', 'ln'], ['a', 'Gain 9', 'ln']] }, (v, x, y) => {
    const st = (r, w, c, q) => { const p = [[32.4, -r]]; for (let a = -90; a <= 90; a += 5) p.push([40 + r * Math.cos(a * Math.PI / 180), r * Math.sin(a * Math.PI / 180)]); p.push([32.4, r]); v.append(path(p.map(z => [x(z[0]), y(z[1])]), c, w, q)); };
    st(3, 1.6, css('--ink-2')); st(6, 1.6, css('--ink-2')); st(4.5, 1.2, css('--mute'), '5 5');
    v.append(path(d.g3.map(p => [x(p[0]), y(p[1])]), ink('b'), 2.6), path(d.g9.map(p => [x(p[0]), y(p[1])]), ink('a'), 2.6));
  });
});

chart('prevmap', (el, data) => {
  const d = data.preview;
  plan(el, { title: 'The preview on the published path', box: [28.4, 48.6, -19, 2.6], bar: 5, foot: 26, max: 420, legend: [['mute', 'Published path', 'ln'], ['a', 'Preview of the car', 'ln']] }, (v, x, y) => {
    for (const p of d.l) cone(v, x(p[0]), y(p[1]), 'b', 3.4); for (const p of d.r) cone(v, x(p[0]), y(p[1]), 'y', 3.4);
    v.append(path(d.path.map(p => [x(p[0]), y(p[1])]), ink('mute'), 1.6)); d.path.forEach(p => v.append(s('circle', { cx: x(p[0]), cy: y(p[1]), r: 2.4, fill: ink('mute') })));
    v.append(path(d.xy.map(p => [x(p[0]), y(p[1])]), ink('a'), 3));
    const i = d.now.indexOf(Math.min(...d.now)); v.append(s('circle', { cx: x(d.xy[i][0]), cy: y(d.xy[i][1]), r: 5.5, fill: ink('b'), stroke: css('--paper'), 'stroke-width': 2 }), s('text', { x: x(d.xy[i][0]) - 6, y: y(d.xy[i][1]) + 24, 'text-anchor': 'middle', class: 's' }, 'critical place'));
    car(v, x(d.car[0]), y(d.car[1]), d.car[2], 15);
  });
});
chart('prevspeed', (el, data) => {
  const d = data.preview, i = d.now.indexOf(Math.min(...d.now)), v0 = d.now[i], br = d.ahead.map(q => [q, Math.sqrt(Math.max(0, v0 * v0 - 4 * Math.max(0, q - d.late)))]);
  xy(el, { title: 'Speed limits ahead of the car', height: w => w < 420 ? 300 : 372, x: { label: 'Distance ahead of the car (m)', min: 0, max: 14.5 }, y: { label: 'Speed (m/s)', min: 0, max: 10, ticks: [0, 2, 4, 6, 8, 10] },
    refs: [{ x: d.late }],
    series: [{ name: 'Limit of the corner', color: 'b', dots: false, width: 2.4, points: d.ahead.map((q, j) => [q, d.corner[j]]).filter(p => p[1] < 11) }, { name: 'Braking curve of this tick', color: 'a', dots: false, width: 2.4, points: br }],
    notes: [{ x: d.late, y: .5, dx: 7, text: 'brakes act' }, { x: 0.2, y: v0, dy: -9, text: v0.toFixed(2) }, { x: d.ahead[i], y: d.corner[i], dx: 4, dy: 24, text: '' }], table: null });
});

const lap = (key, label, max, extra) => (el, data) => {
  const d = data.hairpin, q = k => d[k][key].map((v, i) => [i * d.ds, v]), zone = (a, b, n) => ({ name: n, color: 'mute', band: true, line: false, dots: false, points: [{ x: a, y: 0, lo: 0, hi: max }, { x: b, y: 0, lo: 0, hi: max }] });
  xy(el, { height: w => w < 520 ? 240 : 270, x: { label: 'Distance along the lap (m)', min: 0, max: 201.5 }, y: { label, min: 0, max },
    series: [zone(80, 93.5, 'Hairpins, 4.5 m radius'), zone(187.5, 201.5), { name: 'Speed from the lookahead point', color: 'b', dots: false, points: q('before') }, { name: 'Speed from the preview', color: 'a', dots: false, points: q('after') }], table: null, ...extra });
};
chart('hairv', lap('v', 'Speed (m/s)', 8));
chart('haira', lap('a', 'Lateral acceleration (m/s²)', 8, { refs: [{ y: 3 }], notes: [{ x: 2, y: 3, dy: -7, text: 'limit, 3 m/s²' }] }));

const skid = (key, title) => (el, data) => {
  const d = data.skid, [px, py, a] = d[key], c = Math.cos(a), q = Math.sin(a);
  plan(el, { title, box: [-20.8, 20.8, -12.4, 12.4], bar: 5, foot: 26, max: 400 }, (v, x, y, k) => {
    for (const g of [-1, 1]) for (const r of [7.511, 10.739]) {
      const ox = px + g * 9.125 * c, oy = py + g * 9.125 * q, p = [];
      for (let i = 0; i <= 120; i++) { const t = i / 120 * 2 * Math.PI, X = ox + r * Math.cos(t), Y = oy + r * Math.sin(t); if (r < 9 || Math.hypot(X - (px - g * 9.125 * c), Y - (py - g * 9.125 * q)) > 10.7) p.push([x(X), y(Y)]); else if (p.length) { v.append(path(p.splice(0), ink('a'), 1.4)); } }
      if (p.length) v.append(path(p, ink('a'), 1.4));
    }
    d.p.forEach((p, i) => p[1] > -12.2 && cone(v, x(p[0]), y(p[1]), d.k[i], 3.2));
  });
};
chart('skid0', skid('prior', 'Layout from the staging pose'));
chart('skid1', skid('fit', 'Layout after the fit'));
chart('skidres', (el, data) => {
  const d = data.skid, q = k => d[k].filter((_, i) => d.inl[i]).map(v => ({ v: v * 100, tip: `${(v * 100).toFixed(1)} cm` }));
  strip(el, { x: { label: 'Radial residual of each ring cone (cm)', min: -140, max: 140 }, rows: [{ label: 'From the staging pose, RMS 75.7 cm', color: 'b', values: q('r0') }, { label: 'After the fit, RMS 2.7 cm', color: 'a', values: q('r1') }] });
});

/* The finish with a gyro bias: odometry alone and with the cones at the start. */
const finish = m => (el, data) => {
  const rows = data.finishcones.filter(r => +r.lap_m === m), line = k => rows.map(r => [+r.bias_mrad_s, +r[k]]);
  xy(el, { title: `Lap of ${m} m`, height: 280, x: { label: 'Gyro bias (mrad/s)', min: 0, max: 18 }, y: { label: 'Laps that end within 1 m (%)', min: 0, max: 105, ticks: [0, 25, 50, 75, 100], tipFmt: v => v + '%' },
    series: [{ name: 'With the cones at the start', color: 'a', points: line('cones') }, { name: 'Odometry alone', color: 'b', points: line('odometry') }] });
};
chart('finish330', finish(330));
chart('finish500', finish(500));

chart('maps', (el, data) => {
  const lev = 5, mixc = i => `color-mix(in oklab, var(--b), var(--a) ${Math.round(100 * i / (lev - 1))}%)`, at = v => Math.max(0, Math.min(lev - 1, Math.floor((v - 3.25) / .35)));
  const key = h('div', { class: 'legend', style: 'align-items:center' }, h('span', {}, 'Speed below 3.6 m/s'), h('i', { style: `display:inline-block;width:130px;height:8px;border-radius:2px;background:linear-gradient(90deg in oklab,var(--b),var(--a))` }), h('span', {}, 'above 4.65 m/s'));
  el.append(key);
  const grid = h('div', { style: 'display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,265px),1fr));gap:18px 26px' }); el.append(grid);
  for (const m of data.maps) {
    const box = h('div', { 'data-alt': `${m.name}: cones and the path that the car drove` }); grid.append(box);
    const X = [...m.l, ...m.r].map(p => p[0]), Y = [...m.l, ...m.r].map(p => p[1]);
    box.append(h('p', { class: 'ct', style: 'margin-bottom:4px' }, m.name));
    plan(box, { box: [Math.min(...X) - 2, Math.max(...X) + 2, Math.min(...Y) - 2, Math.max(...Y) + 2], bar: 20, foot: 26, pad: 4, max: 245 }, (v, x, y, k, w, H) => {
      for (const p of m.l) cone(v, x(p[0]), y(p[1]), 'b', 1.3); for (const p of m.r) cone(v, x(p[0]), y(p[1]), 'y', 1.3);
      let run = [m.p[0]], l = at(m.v[0]);
      const put = () => run.length > 1 && v.append(path(run.map(p => [x(p[0]), y(p[1])]), mixc(l), 1.9));
      for (let i = 1; i < m.p.length; i++) { run.push(m.p[i]); if (at(m.v[i]) !== l) { put(); run = [m.p[i]]; l = at(m.v[i]); } }
      put();
      v.append(s('text', { x: w - 4, y: H - 9, 'text-anchor': 'end' }, `${m.len} m in ${(+m.lap).toFixed(1)} s`));
    });
  }
});

chart('cte', (el, data) => {
  const rows = data.cte, rh = 34;
  el.append(legend([['mute', 'Largest', 'pt'], ['b', '95th percentile', 'pt'], ['a', 'Median', 'pt']]));
  plot(el, rows.length * rh + 52, (v, w, H) => {
    const narrow = w < 520, L = narrow ? 8 : 218, R = w - 16, B = H - 46, x = lin(0, .8, L, R);
    for (const t of [0, .2, .4, .6, .8]) v.append(s('line', { x1: x(t), x2: x(t), y1: 0, y2: B, stroke: css('--rule') }), s('text', { x: x(t), y: B + 20, 'text-anchor': 'middle' }, t.toFixed(1)));
    v.append(s('text', { x: R, y: B + 41, 'text-anchor': 'end' }, 'Distance of the rear axle from the centerline (m)'));
    v.append(s('line', { x1: x(.75), x2: x(.75), y1: 0, y2: B, stroke: css('--ink-2'), 'stroke-dasharray': '5 4' }));
    rows.forEach((r, i) => {
      const y = i * rh + (narrow ? 25 : 18);
      v.append(s('text', narrow ? { x: L, y: y - 9, class: 's' } : { x: L - 14, y: y + 5, 'text-anchor': 'end', class: 's' }, r.name));
      v.append(s('line', { x1: x(0), x2: x(r.max), y1: y, y2: y, stroke: css('--mute'), 'stroke-width': 2 }), s('line', { x1: x(r.p50), x2: x(r.p95), y1: y, y2: y, stroke: ink('b'), 'stroke-width': 4, opacity: .45 }));
      for (const [k, c, n] of [['max', 'mute', 'largest'], ['p95', 'b', '95th percentile'], ['p50', 'a', 'median']]) v.append(s('circle', { cx: x(r[k]), cy: y, r: 5.2, fill: ink(c), stroke: css('--paper'), 'stroke-width': 1.5, 'data-tip': `${r[k].toFixed(3)} m, ${n}\n${r.name}` }));
    });
  });
  dataTable(el, ['Course', 'Laps', 'Median (m)', '95th percentile (m)', 'Largest (m)'], rows.map(r => [r.name, r.n, r.p50.toFixed(3), r.p95.toFixed(3), r.max.toFixed(3)]));
});

chart('cpu', (el, data) => {
  const f = v => v >= 1000 ? (v / 1000).toFixed(2) + ' ms' : v >= 100 ? v.toFixed(0) + ' µs' : v.toFixed(1) + ' µs', rows = data.cpu.map(r => Object.fromEntries(Object.entries(r).map(([k, v]) => [k, k === 'op' ? v : +v])));
  el.append(legend([['mute', 'Python'], ['a', 'C++']]));
  plot(el, rows.length * 62 + 48, (v, w, H) => {
    const L = 8, R = w - 78, B = H - 44, x = log(5, 20000, L, R);
    for (const t of [10, 100, 1000, 10000]) v.append(s('line', { x1: x(t), x2: x(t), y1: 0, y2: B, stroke: css('--rule') }), s('text', { x: x(t), y: B + 20, 'text-anchor': 'middle' }, t < 1000 ? t + ' µs' : t / 1000 + ' ms'));
    rows.forEach((r, i) => {
      const y = i * 62 + 14; v.append(s('text', { x: L, y, class: 's', style: 'paint-order:stroke;stroke:var(--paper);stroke-width:6px' }, r.op));
      [['py', '--mute'], ['cpp', '--a']].forEach(([k, c], j) => {
        const q = y + 15 + j * 18, a = r[k + '50'], b = r[k + '99'];
        v.append(s('line', { x1: x(a), x2: x(b), y1: q, y2: q, stroke: css(c), 'stroke-width': 6, opacity: .45, 'stroke-linecap': 'round' }), s('circle', { cx: x(a), cy: q, r: 5, fill: css(c), 'data-tip': `median ${f(a)}\n99th percentile ${f(b)}` }), s('text', { x: x(b) + 9, y: q + 5 }, f(a)));
      });
    });
  });
  dataTable(el, ['Tick', 'Python p50 (µs)', 'Python p99 (µs)', 'C++ p50 (µs)', 'C++ p99 (µs)'], rows.map(r => [r.op, r.py50, r.py99, r.cpp50, r.cpp99]));
});
