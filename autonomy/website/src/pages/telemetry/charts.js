const load = [
  ['Critical bus, about 333 Hz', '8 identifiers', 2658, 'a'],
  ['Critical bus, 83 to 133 Hz', '15 identifiers', 1332, 'a'],
  ['Critical bus, 10 Hz', '12 identifiers', 118, 'a'],
  ['Critical bus, 1 Hz', '58 identifiers', 58, 'a'],
  ['Data bus, 333 Hz', '4 identifiers', 1336, 'd'],
];
chart('load', el => hbars(el, {
  max: 3000,
  rows: load.map(r => ({ label: r[0], note: r[1], bars: [{ v: r[2], c: r[3], t: `${fmt(r[2])} frames/s` }] })),
}));

const pct = v => (v >= .1 ? Math.round(100 * v) : +(100 * v).toPrecision(2)) + '%';
chart('rtt', (el, data) => {
  const f = k => data.rtt[k].map(p => ({ x: p[0], y: p[1], tip: `${pct(p[1])} of probes above ${p[0]} ms` }));
  xy(el, {
    x: { label: 'Round trip (ms, log scale)', log: true, min: 30, max: 360, ticks: [30, 50, 100, 200, 300] },
    y: { label: 'Share of probes above this value (log scale)', log: true, min: .0003, max: 1, ticks: [1, .1, .01, .001], fmt: v => 100 * v + '%' },
    series: [
      { name: 'No load', color: 'm', points: f('idle').filter(p => p.y >= .0003), dots: false, width: 5 },
      { name: '2 Mbit/s streams', color: 'a', points: f('video').filter(p => p.y >= .0003), dots: false, width: 2.4 },
      { name: 'TCP upload', color: 'b', points: f('flood'), dots: false, width: 2.4 },
    ],
    table: { head: ['Condition', 'Probes', 'Median (ms)', '99th percentile (ms)', 'Maximum (ms)'], rows: [['No load', '39,424', 46, 80, 195], ['2 Mbit/s streams', '4,783', 45.9, 77.0, 176], ['TCP upload', '511', 195, 297, 335]] },
  });
});

const span = { min: -10, max: 40, ticks: [-10, 0, 10, 20, 30, 40] };
chart('floodtcp', (el, data) => xy(el, {
  height: 190, x: span, y: { label: 'TCP throughput (Mbit/s)', min: 0, max: 25, ticks: [0, 10, 20] },
  series: [{ color: 'c', dots: false, points: data.flood.tcp.map((v, i) => ({ x: 3.25 + i * data.flood.bin_s, y: v, tip: `${v} Mbit/s` })) }], table: null,
}));
chart('floodrtt', (el, data) => xy(el, {
  height: 270, x: { label: 'Time (s)', ...span }, y: { label: 'Round trip (ms)', min: 0, max: 350, ticks: [0, 100, 200, 300] },
  series: [{ color: 'b', dots: false, width: 1.5, points: data.flood.rtt.filter(p => p[0] >= -10 && p[0] <= 40) }], table: null,
}));

chart('lapspeed', (el, data) => {
  const d = data.laps, end = d.s.at(-1), f = v => v.map((q, i) => ({ x: 100 * d.s[i] / end, y: q, tip: `slower lap ${d.v1[i].toFixed(1)} m/s\nfaster lap ${d.v2[i].toFixed(1)} m/s` }));
  xy(el, {
    height: 270, x: { label: 'Share of the lap distance (%)', min: 0, max: 100 }, y: { label: 'Speed (m/s)', min: 0, max: 18, ticks: [0, 5, 10, 15] },
    series: [{ name: 'Slower lap, 41.94 s', color: 'm', points: f(d.v1), dots: false }, { name: 'Faster lap, 39.89 s', color: 'a', points: f(d.v2), dots: false }], table: null,
  });
});
chart('lapdelta', (el, data) => {
  const d = data.laps, end = d.s.at(-1);
  xy(el, {
    title: 'Time delta', height: 270, x: { label: 'Share of the lap distance (%)', min: 0, max: 100, ticks: [0, 25, 50, 75, 100] }, y: { label: 'Faster minus slower lap (s)', min: -3, max: .5, ticks: [0, -1, -2, -3] },
    series: [{ color: 'a', dots: false, points: d.dt.map((q, i) => ({ x: 100 * d.s[i] / end, y: q, tip: `${q.toFixed(2)} s` })) }], table: null,
  });
});
chart('lapline', (el, data) => {
  const { x, y, v } = data.outline, lo = Math.min(...v), hi = Math.max(...v), ys = Math.max(...y) - Math.min(...y), y0 = Math.min(...y), x0 = Math.min(...x), xs = Math.max(...x) - x0;
  const shade = q => `color-mix(in oklab, var(--a) ${Math.round(100 * (q - lo) / (hi - lo))}%, var(--b))`;
  el.append(h('p', { class: 'ct' }, 'Speed along the lap'));
  plot(el, 270, (g, w, H) => {
    const k = Math.min((w - 24) / xs, (H - 78) / ys), ox = (w - k * xs) / 2, oy = 10 + (H - 78 - k * ys) / 2, X = i => ox + k * (x[i] - x0), Y = i => oy + k * (y0 + ys - y[i]);
    for (let i = 1; i < x.length; i++) g.append(s('line', { x1: X(i - 1), y1: Y(i - 1), x2: X(i), y2: Y(i), stroke: shade(v[i]), 'stroke-width': 5, 'stroke-linecap': 'round' }));
    const bw = Math.min(180, w - 160), bx = (w - bw) / 2, n = 24;
    for (let i = 0; i < n; i++) g.append(s('rect', { x: bx + i * bw / n, y: H - 30, width: bw / n + .6, height: 9, fill: shade(lo + (i + .5) / n * (hi - lo)) }));
    g.append(s('text', { x: bx - 8, y: H - 21, 'text-anchor': 'end' }, `${lo.toFixed(0)} m/s`), s('text', { x: bx + bw + 8, y: H - 21 }, `${hi.toFixed(0)} m/s`));
  });
});

chart('steer', (el, data) => {
  const t0 = data.steer.logged[0][0];
  xy(el, {
    x: { label: 'Time (s)', min: 0, max: 10 }, y: { label: 'Angle (°)', min: -140, max: 140, ticks: [-100, -50, 0, 50, 100] },
    series: [
      { name: 'Value in the log', color: 'm', line: false, dots: true, r: 3.4, points: data.steer.logged.filter(p => !p[2]).map(p => ({ x: p[0] - t0, y: p[1], tip: `logged ${p[1].toFixed(1)}°` })) },
      { name: 'Decoded handwheel angle', color: 'a', dots: false, width: 2.6, points: data.steer.path.map(p => ({ x: p[0] - t0, y: p[1], tip: `decoded ${p[1].toFixed(1)}°` })) },
    ],
    refs: [{ y: 121 }, { y: -123 }], table: null,
  });
});

const fit = [[0, 0], [5, .29], [10, 1.43], [20, 3.71], [30, 5.97], [45, 9.30], [60, 12.54], [75, 15.66], [90, 18.63], [105, 21.44], [120.8, 24.20]];
chart('curve', (el, data) => xy(el, {
  x: { label: 'Handwheel angle (°), left is positive', min: -130, max: 130, ticks: [-120, -80, -40, 0, 40, 80, 120] }, y: { label: 'Effective wheel angle (°)', min: -27, max: 27, ticks: [-20, -10, 0, 10, 20] },
  series: [
    { name: 'Fitted curve', color: 'b', dots: false, width: 2, points: [...fit.slice(1).reverse().map(p => [-p[0], -p[1]]), ...fit] },
    { name: 'Measured, 95% interval', color: 'a', line: false, dots: true, points: data.curve.map(p => ({ x: p[0], y: p[1], lo: p[2], hi: p[3], tip: `${p[0]}° at the handwheel\n${p[1]}° effective, ${p[2]} to ${p[3]}\n${p[4]} samples` })) },
  ],
  table: { head: ['Handwheel (°)', 'Effective wheel angle (°)', '95% from', '95% to', 'Samples'], rows: data.curve },
}));
