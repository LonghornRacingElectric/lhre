const KIND = {
  odom_spike: ['One odometry sample at 410 m/s', 'b'], odom_nan: ['NaN in the odometry', 'b'],
  geofence: ['Car crosses a 20 m fence', 'b'], cmd_nan: ['NaN in the steering command', 'b'],
  controller_pause: ['Controller frozen', 'a'], controller_kill: ['Controller killed', 'a'], ekf_kill: ['Estimator killed', 'a'],
  imu_drop: ['IMU stream stops', 'a'], wheel_drop: ['Wheel speeds stop', 'a'], lidar_drop: ['LiDAR stream stops', 'd'],
  mission_kill: ['Mission manager killed', 'm'],
  steer_freeze: ['Steering actuator stuck', 'c'],
};
const GROUPS = [['b', 'Invalid value', .2], ['a', 'Stale stream', .45], ['d', 'LiDAR', .5], ['m', 'Mission status', .7], ['c', 'Steering', 1]];

chart('detect', (el, data) => {
  const key = legend(GROUPS.map(([c, n]) => [c, n, 'pt']));
  el.append(key);
  const rows = Object.entries(KIND).map(([k, [label, color]]) => ({ label, color, runs: data.faults.filter(r => r.case === k) }));
  plot(el, w => rows.length * (w < 620 ? 46 : 34) + 62, (v, w, H) => {
    const narrow = w < 620, rh = narrow ? 46 : 34, L = narrow ? 6 : 250, R = w - 16, B = rows.length * rh + 10, x = lin(0, 1.05, L, R);
    for (const t of [0, .2, .4, .6, .8, 1]) v.append(s('line', { x1: x(t), x2: x(t), y1: 0, y2: B, stroke: css('--rule') }), s('text', { x: x(t), y: B + 20, 'text-anchor': 'middle' }, t.toFixed(1)));
    v.append(s('text', { x: R, y: B + 42, 'text-anchor': 'end' }, 'Time from the fault to the trip (s)'));
    rows.forEach((r, i) => {
      const y = i * rh + (narrow ? 34 : 22), T = r.runs[0].limit, col = ink(r.color);
      v.append(narrow ? s('text', { x: L, y: y - 13, stroke: css('--paper'), 'stroke-width': 5, 'paint-order': 'stroke' }, r.label) : s('text', { x: L - 14, y: y + 5, 'text-anchor': 'end' }, r.label));
      v.append(s('rect', { x: x(0), y: y - 6, width: x(T) - x(0), height: 12, fill: col, opacity: .16 }), s('line', { x1: x(T), x2: x(T), y1: y - 11, y2: y + 11, stroke: css('--ink'), 'stroke-width': 2.5 }));
      if (!i) v.append(s('text', { x: x(T) + 8, y: y + 5, class: 's' }, 'limit'));
      const trips = r.runs.map(q => q.trip);
      r.runs.forEach((q, j) => v.append(s('circle', { cx: x(q.trip), cy: y + (j % 2 ? 2.5 : -2.5), r: 4.5, fill: col, opacity: .75, stroke: css('--paper'), 'stroke-width': 1 })));
      v.append(s('rect', { x: x(Math.min(...trips)) - 10, y: y - 14, width: x(Math.max(...trips)) - x(Math.min(...trips)) + 20, height: 28, class: 'hit', 'data-tip': `${Math.min(...trips).toFixed(3)} to ${Math.max(...trips).toFixed(3)} s\n${r.label}, limit ${T.toFixed(2)} s, 6 runs` }));
    });
  });
  dataTable(el, ['Fault', 'Runs', 'Fastest (s)', 'Slowest (s)', 'Limit (s)'], rows.map(r => {
    const t = r.runs.map(q => q.trip);
    return [r.label, t.length, Math.min(...t).toFixed(3), Math.max(...t).toFixed(3), r.runs[0].limit.toFixed(2)];
  }));
});

const stop = (el, data, c) => {
  const [, name, T] = GROUPS.find(g => g[0] === c);
  xy(el, {
    title: `${name}, T = ${T.toFixed(2)} s`, height: 250, x: { label: 'Speed at the fault (m/s)', min: 2, max: 8.2, ticks: [2, 3, 4, 5, 6, 7, 8] }, y: { label: 'Stop distance (m)', min: 0, max: 16, ticks: [0, 4, 8, 12, 16] },
    series: [
      { color: 'm', points: Array.from({ length: 63 }, (_, i) => { const v = 2 + i * .1; return { x: v, y: v * (T + .2) + v * v / 12, tip: `${(v * (T + .2) + v * v / 12).toFixed(1)} m allowed\nat ${v.toFixed(1)} m/s` }; }), dots: false, dash: true },
      { color: c, line: false, dots: true, r: 5, points: data.faults.filter(r => KIND[r.case][1] === c).map(r => ({ x: r.v, y: r.stop, tip: `${r.stop.toFixed(2)} m of ${r.bound.toFixed(2)} m\n${KIND[r.case][0]}, ${r.v.toFixed(2)} m/s` })) },
    ],
    table: null,
  });
};
chart('stop-b', (el, data) => stop(el, data, 'b'));
chart('stop-a', (el, data) => stop(el, data, 'a'));
chart('stop-d', (el, data) => stop(el, data, 'd'));
chart('stop-m', (el, data) => stop(el, data, 'm'));
chart('stop-c', (el, data) => stop(el, data, 'c'));
chart('stop-share', (el, data) => hist(el, { title: 'Share of the allowance, all runs', height: 250, bins: 12, min: 40, max: 100, x: { label: 'Stop / allowance (%)' }, y: { label: 'Runs' }, series: [{ color: 'm', values: data.faults.map(r => 100 * r.stop / r.bound) }] }));
chart('stop-table', (el, data) => dataTable(el, ['Group', 'Runs', 'Speed (m/s)', 'Longest stop (m)', 'Allowed (m)'], GROUPS.flatMap(([c, n]) => [3, 5, 8].map(t => {
  const q = data.faults.filter(r => KIND[r.case][1] === c && r.tier === t).sort((a, b) => b.stop - a.stop);
  return [n, q.length, q[0].v.toFixed(2), q[0].stop.toFixed(2), q[0].bound.toFixed(2)];
}))));

chart('freeze', el => hbars(el, {
  max: 5.2, legend: [['m', 'Fault cannot show'], ['b', 'Yaw rate rule'], ['a', 'Angle reference']],
  rows: [
    { label: '3 m/s tier', bars: [{ v: 4.531, c: 'b', t: '4.53 s' }, { parts: [{ v: 3.879, c: 'm' }, { v: .252, c: 'a' }], t: '3.88 + 0.25 s' }] },
    { label: '5 m/s tier', bars: [{ v: 3.032, c: 'b', t: '3.03 s' }, { parts: [{ v: .579, c: 'm' }, { v: .25, c: 'a' }], t: '0.58 + 0.25 s' }] },
    { label: '8 m/s tier', bars: [{ v: 0, c: 'b', t: 'no trip', tip: 'no trip in one run\nIn the other, a different check stopped the car after 2.08 s' }, { parts: [{ v: .828, c: 'm' }, { v: .25, c: 'a' }], t: '0.83 + 0.25 s' }] },
  ],
  table: { head: ['Tier', 'Rule', 'Run', 'Trip after the freeze (s)', 'Of that, fault cannot show (s)'], rows: [
    ['3 m/s', 'Yaw rate', '1 and 2', '4.53, 4.53', ''], ['3 m/s', 'Angle', '1 and 2', '4.13, 4.13', '3.88, 3.88'],
    ['5 m/s', 'Yaw rate', '1 and 2', '3.03, 2.98', ''], ['5 m/s', 'Angle', '1 and 2', '0.83, 0.78', '0.58, 0.53'],
    ['8 m/s', 'Yaw rate', '1 and 2', 'none, 2.08 by another check', ''], ['8 m/s', 'Angle', '1 and 2', '1.08, 0.93', '0.83, 0.68']] },
}));

const tail = (el, data, what, title, label, max, refs) => {
  const pts = g => data.link.filter(r => r.what === what && r.group === g).map(r => ({ x: r.ms, y: r.fraction, tip: `${+(100 * r.fraction).toPrecision(2)}% take longer\nthan ${r.ms} ms` }));
  xy(el, {
    title, height: 320, x: { label, min: 0, max }, y: { label: 'Fraction longer', log: true, min: 2e-5, max: 1, ticks: [1e-4, 1e-3, .01, .1, 1], fmt: v => v < .001 ? '0.01%' : `${+(100 * v).toPrecision(1)}%` },
    series: [{ name: 'No test traffic', color: 'a', points: pts('quiet'), dots: false }, { name: 'TCP upload', color: 'b', points: pts('flood'), dots: false }], refs,
    table: null,
  });
};
chart('rtt', (el, data) => tail(el, data, 'rtt', 'Round trip time', 'Round trip (ms)', 350));
chart('gap', (el, data) => tail(el, data, 'gap', 'Time between replies', 'Gap (ms)', 350, [{ x: 50, text: 'sent every 50 ms' }]));

chart('rejoin', (el, data) => xy(el, {
  height: 320, x: { label: 'Arrival after the first reply (ms)', min: -10, max: 500, ticks: [0, 100, 200, 300, 400, 500] }, y: { label: 'Age on arrival (s)', min: 0, max: 7 },
  series: [
    { name: 'Held by the path', color: 'b', line: false, dots: true, r: 2.9, points: data.rejoin.filter(r => r.arrival_s < .0405).map(r => ({ x: 1000 * r.arrival_s, y: r.age_s, tip: `${r.age_s.toFixed(2)} s old\narrived at ${Math.round(1000 * r.arrival_s)} ms` })) },
    { name: 'Live', color: 'a', line: false, dots: true, r: 4, points: data.rejoin.filter(r => r.arrival_s >= .0405 && r.arrival_s < .5).map(r => ({ x: 1000 * r.arrival_s, y: r.age_s, tip: `${r.age_s.toFixed(2)} s old\narrived at ${Math.round(1000 * r.arrival_s)} ms` })) },
  ],
  notes: [{ x: 60, y: 5.6, text: '79 probes in 40 ms' }], table: null,
}));
