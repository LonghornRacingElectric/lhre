document.head.append(h('style', {}, '.f-mute{background:var(--mute)}')); // the light grey as a series colour: 'mute'
/* A plan view with equal axes. draw(svg, x, y, k): x and y map metres to pixels, k is pixels per metre. */
function plan(el, o, draw) {
  const [x0, x1, y0, y1] = o.box, pad = o.pad || 14;
  if (o.title) el.append(h('p', { class: 'ct' }, o.title));
  if (o.legend) el.append(legend(o.legend));
  plot(el, w => Math.min(o.max || 520, Math.round((w - 2 * pad) * (y1 - y0) / (x1 - x0) + 2 * pad + (o.foot || 0))), (v, w, H) => {
    const k = Math.min((w - 2 * pad) / (x1 - x0), (H - 2 * pad - (o.foot || 0)) / (y1 - y0)), ox = (w - k * (x1 - x0)) / 2;
    const x = m => ox + (m - x0) * k, y = m => pad + (y1 - m) * k;
    draw(v, x, y, k, w, H);
    if (o.bar) {
      const bx = pad, by = H - 10;
      v.append(s('path', { d: `M${bx} ${by - 4}V${by}H${bx + o.bar * k}V${by - 4}`, fill: 'none', stroke: css('--ink-2') }), s('text', { x: bx + o.bar * k + 8, y: by + 1 }, o.bar + ' m' + (o.barText || '')));
    }
  });
}
const arrow = (x, y, dx, dy, col, w = 1.6) => {
  const n = Math.hypot(dx, dy); if (n < 1.5) return s('circle', { cx: x, cy: y, r: 1.2, fill: col });
  const u = dx / n, q = dy / n, a = Math.min(4.5, n * .45);
  return s('path', { d: `M${x} ${y}L${x + dx} ${y + dy}M${x + dx - a * (u - .6 * q)} ${y + dy - a * (q + .6 * u)}L${x + dx} ${y + dy}L${x + dx - a * (u + .6 * q)} ${y + dy - a * (q - .6 * u)}`, fill: 'none', stroke: col, 'stroke-width': w, 'stroke-linecap': 'round' });
};

chart('study', (el, data) => hbars(el, {
  legend: [['m', 'IMU channel without errors'], ['b', 'White noise and startup bias']], max: 9.4,
  ref: { v: .5, text: 'gate limit, 0.5 m' },
  rows: data.study.map(r => ({ label: r.course, note: r.note, bars: [{ v: +r.clean, c: 'm', t: (+r.clean).toFixed(2) + ' m' }, { v: +r.noisy, c: 'b', t: (+r.noisy).toFixed(2) + ' m' }] })),
}));

chart('allan', (el, data) => {
  const d = data.allan, z = k => d.tau.map((t, i) => [t, d[k][i]]);
  xy(el, {
    title: 'Allan deviation', height: 340,
    x: { label: 'Averaging time (s)', log: true, min: .005, max: 6, ticks: [.01, .1, 1], fmt: String },
    y: { label: 'Allan deviation (mdps)', log: true, min: 1, max: 300, ticks: [1, 10, 100], fmt: String },
    series: [
      { name: 'x', color: 'mute', points: z('x'), dots: false },
      { name: 'y', color: 'c', points: z('y'), dots: false },
      { name: 'z (yaw)', color: 'a', points: z('z'), dots: false, width: 2.6 },
      { name: 'Data sheet density', color: 'b', dash: true, dots: false, points: [.005, .02, .1, 1, 5].map(t => [t, 4.5 / Math.sqrt(2 * t)]) },
    ], table: null,
  });
});
chart('psd', (el, data) => {
  const d = data.psd, z = k => d.f.map((t, i) => [t, d[k][i]]);
  xy(el, {
    title: 'Noise density', height: 340,
    x: { label: 'Frequency (Hz)', min: 0, max: 100 },
    y: { label: 'Amplitude density (mdps/\u221aHz)', log: true, min: 1, max: 300, ticks: [1, 10, 100], fmt: String },
    series: [
      { name: 'x', color: 'mute', points: z('x'), dots: false, width: 1.4 },
      { name: 'y', color: 'c', points: z('y'), dots: false, width: 1.4 },
      { name: 'z (yaw)', color: 'a', points: z('z'), dots: false, width: 2 },
      { name: 'Data sheet density', color: 'b', dash: true, dots: false, points: [[0, 4.5], [100, 4.5]] },
    ], notes: [{ x: 32, y: 190, text: '29 Hz line' }], table: null,
  });
});

chart('temp', (el, data) => xy(el, {
  height: 320, x: { label: 'Core temperature of the sensor (\u00b0C)', min: 44, max: 74 }, y: { label: 'Gyro reading at rest (\u00b0/s)', min: -5, max: 2, ticks: [-4, -3, -2, -1, 0, 1] },
  series: [['x', 'mute', 'x'], ['y', 'c', 'y'], ['z (yaw)', 'a', 'z']].map(([name, color, k]) => ({ name, color, line: false, dots: true, r: 4, points: data.gyro.map(r => ({ x: +r.temp, y: +r[k], tip: `${name}\n${(+r[k]).toFixed(2)} \u00b0/s at ${(+r.temp).toFixed(1)} \u00b0C` })) })),
  table: null,
}));

chart('drift', (el, data) => {
  const d = data.drift;
  xy(el, {
    height: w => w < 520 ? 300 : 380, x: { label: 'Distance driven (m)', min: 0, max: 500 }, y: { label: 'Position error (m)', min: 0, max: .14 },
    series: [
      ...d.laps.map((l, i) => ({ name: i ? null : 'Each lap', color: 'mute', width: .8, dots: false, points: l.e.map((e, j) => ({ x: j * d.ds, y: e, tip: `${l.k}\n${e.toFixed(3)} m after ${j * d.ds} m` })) })),
      { name: 'RMS of all laps', color: 'a', width: 3, dots: false, points: d.s.map((x, i) => [x, d.rms[i]]) },
      { name: 'Sensor white noise alone', color: 'b', width: 2.4, dash: true, dots: false, points: d.s.map((x, i) => [x, d.pred[i]]) },
    ], table: null,
  });
});

chart('heading', (el, data) => {
  const d = data.heading;
  xy(el, {
    height: w => w < 520 ? 300 : 340, x: { label: 'Time since the start of the filter (s)', min: 0, max: 118 }, y: { label: 'Heading error (mrad)', min: -2, max: 2 },
    series: [
      { name: 'One standard deviation, gyro white noise', color: 'b', band: true, line: false, dots: false, points: d.t.map((t, i) => ({ x: t, y: 0, lo: -d.pred[i], hi: d.pred[i] })) },
      ...d.laps.map((l, i) => ({ name: i ? null : 'Each lap', color: 'mute', width: .8, dots: false, points: l.map((e, j) => [j, e]) })),
      { name: 'RMS of all laps', color: 'a', width: 3, dots: false, points: d.t.map((x, i) => [x, d.rms[i]]) },
    ], table: null,
  });
});

chart('biasmap', (el, data) => {
  const d = data.biaslap, X = [...d.x, ...d.bx], Y = [...d.y, ...d.by];
  plan(el, { title: 'One lap, 491 m', box: [Math.min(...X), Math.max(...X), Math.min(...Y), Math.max(...Y)], bar: 20, foot: 26, max: 420, legend: [['mute', 'True path', 'ln'], ['b', 'Dead reckoning, 1 mrad/s bias', 'ln']] }, (v, x, y) => {
    const ln = (a, b, c, w) => v.append(path(a.map((p, i) => [x(p), y(b[i])]), ink(c), w));
    for (let i = 0; i < d.x.length; i += 6) v.append(s('line', { x1: x(d.x[i]), y1: y(d.y[i]), x2: x(d.bx[i]), y2: y(d.by[i]), stroke: css('--rule'), 'stroke-width': 1 }));
    ln(d.x, d.y, 'mute', 2.4); ln(d.bx, d.by, 'b', 2);
    const [cx, cy] = d.c, sx = x(d.x[0]), sy = y(d.y[0]);
    v.append(s('line', { x1: sx, y1: sy, x2: x(cx), y2: y(cy), stroke: css('--ink-2'), 'stroke-dasharray': '4 4' }));
    v.append(s('circle', { cx: x(cx), cy: y(cy), r: 5, fill: css('--ink-2') }), s('text', { x: x(cx) + 9, y: y(cy) + 5, class: 's' }, 'time-average position'));
    v.append(s('circle', { cx: sx, cy: sy, r: 5, fill: ink('a') }), s('text', { x: sx + 9, y: sy + 16, class: 's' }, 'start'));
  });
});
chart('biascurve', (el, data) => {
  const d = data.biaslap, z = k => d.s.map((q, i) => [q, d[k][i]]);
  xy(el, {
    title: 'Error along that lap', height: 320, x: { label: 'Distance driven (m)', min: 0, max: 490 }, y: { label: 'Position error (m)', min: 0, max: 6.4 },
    series: [
      { name: '0.5 mrad/s, scale 1.01', color: 'b', points: z('b2'), dots: false },
      { name: '0.2 mrad/s, scale 1.005', color: 'c', points: z('b1'), dots: false },
      { name: 'Scale 1.01 alone', color: 'mute', points: z('sc'), dots: false },
    ], refs: [{ y: 5.77 }, { y: 2.28 }], notes: [{ x: 4, y: 5.77, dy: -7, text: 'Gazebo, 5.77 m' }, { x: 4, y: 2.28, dy: -7, text: 'Gazebo, 2.28 m' }], table: null,
  });
});

chart('centroid', (el, data) => hbars(el, {
  legend: [['b', 'Largest along the lap'], ['a', 'At the finish']],
  rows: data.centroid.map(r => ({ label: r.name, note: `${r.L} m, ${r.T} s`, bars: [{ v: +r.max, c: 'b', t: (+r.max).toFixed(1) + ' m' }, { v: +r.end, c: 'a', t: (+r.end).toFixed(1) + ' m' }] })),
}));

chart('mapquiver', (el, data) => {
  const C = data.map.cones, P = data.map.car, g = 40, X = C.map(c => c[0]), Y = C.map(c => c[1]);
  plan(el, { box: [Math.min(...X) - 3, Math.max(...X) + 3, Math.min(...Y) - 3, Math.max(...Y) + 3], bar: 4, barText: ' on the ground, 10 cm of error', foot: 30, max: 620,
    legend: [['a', 'Error of a mapped cone', 'ln'], ['b', 'Error of the estimated pose', 'ln']] }, (v, x, y, k) => {
    v.append(path(P.map(p => [x(p[0]), y(p[1])]), css('--rule'), 1.5));
    for (const p of P.filter((_, i) => i % 2 == 0)) v.append(arrow(x(p[0]), y(p[1]), p[2] * g * k, -p[3] * g * k, ink('b')));
    for (const c of C) {
      v.append(s('circle', { cx: x(c[0]), cy: y(c[1]), r: 2.6, fill: css(c[2] === 'b' ? '--cone-l' : '--cone-r'), 'data-tip': `${(100 * Math.hypot(c[3], c[4])).toFixed(1)} cm\nerror of this cone in the map` }));
      v.append(arrow(x(c[0]), y(c[1]), c[3] * g * k, -c[4] * g * k, ink('a')));
    }
  });
});
chart('mapfit', (el, data) => {
  const C = data.map.cones, q = (i, j) => C.map(c => [c[j] * 100, c[i] * 100]);
  xy(el, {
    height: 340, x: { label: 'Predicted cone error (cm)', min: -11, max: 11, ticks: [-10, -5, 0, 5, 10] }, y: { label: 'Measured cone error (cm)', min: -11, max: 11, ticks: [-10, -5, 0, 5, 10] },
    series: [
      { name: 'x', color: 'a', line: false, dots: true, r: 2.9, points: q(3, 5) },
      { name: 'y', color: 'c', line: false, dots: true, r: 2.9, points: q(4, 6) },
      { color: 'mute', dash: true, dots: false, width: 1.4, points: [[-10.5, -10.5], [10.5, 10.5]] },
    ], table: null,
  });
});

chart('cpu', (el, data) => hbars(el, {
  legend: [['m', 'Python'], ['a', 'C++']],
  rows: data.cpu.map(r => ({ label: r.op, bars: [{ v: +r.py50, c: 'm', t: (+r.py50).toFixed(1) + ' \u00b5s', tip: `p50 ${r.py50} \u00b5s\np99 ${r.py99} \u00b5s` }, { v: +r.cpp50, c: 'a', t: (+r.cpp50).toFixed(1) + ' \u00b5s', tip: `p50 ${r.cpp50} \u00b5s\np99 ${r.cpp99} \u00b5s` }] })),
}));
