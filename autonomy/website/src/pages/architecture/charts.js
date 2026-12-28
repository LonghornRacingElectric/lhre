const step = (data, key) => ['before', 'after'].map((c, i) => ({
  name: i ? 'Steady clock and step check' : 'System clock for everything', color: i ? 'a' : 'b',
  points: data.step.filter(r => r.code === c && r.case === 'B').map(r => [r.t, r[key]]),
}));
chart('steppose', (el, data) => xy(el, { title: 'Position error of the EKF', x: { label: 'Time after the step (s)' }, y: { label: 'm' }, series: step(data, 'pose'), refs: [{ x: 0, text: '-5 s step' }] }));
chart('stepline', (el, data) => xy(el, { title: 'Distance from the centerline', x: { label: 'Time after the step (s)' }, y: { label: 'm' }, series: step(data, 'line'), refs: [{ x: 0, text: '-5 s step' }] }));
chart('budget', el => hbars(el, { title: 'Median age', legend: [['m', 'Half of each timer period'], ['d', 'Computing'], ['c', 'Queueing'], ['a', 'All of the rest in C++']], max: 420, rows: [
  { label: 'Python', bars: [{ parts: [{ v: 175, c: 'm' }, { v: 93, c: 'd' }, { v: 139, c: 'c' }], t: '407 ms', tip: '175 ms timers\n93 ms computing\n139 ms queueing' }] },
  { label: 'C++', bars: [{ parts: [{ v: 175, c: 'm' }, { v: 27, c: 'a' }], t: '202 ms', tip: '175 ms timers\n27 ms computing, transport and queueing' }] }],
  table: { head: ['Stack', 'Timers (ms)', 'Computing (ms)', 'Queueing (ms)', 'Sum (ms)'], rows: [['Python', 175, 93, 139, 407], ['C++', 175, '27 together', '', 202]] } }));
chart('age', (el, data) => {
  const v = (m, i) => data.replay.filter(r => r.recording === 'autocross_s1' && r.mode === m && r.impl === i).map(r => ({ v: r.age50, tip: `${fmt(r.age50)} ms\nreplay ${r.repeat}` }));
  strip(el, { title: 'Median age of each replay', x: { label: 'ms', min: 100, max: 500 }, rows: [
    { label: 'Python, MAXN', color: 'b', values: v('MAXN', 'python') }, { label: 'Python, 30 W', color: 'b', values: v('30W', 'python') },
    { label: 'C++, MAXN', color: 'a', values: v('MAXN', 'cpp') }, { label: 'C++, 30 W', color: 'a', values: v('30W', 'cpp') }] });
});
const NODES = { camera_lidar_fusion: 'Camera fusion', safety_node: 'Safety node', skidpad_planner: 'Skidpad planner', lidar_cone_detector: 'Cone detector', track_builder: 'Track builder', ekf_node: 'EKF', pure_pursuit: 'Pure pursuit', mission_manager: 'Mission manager' };
chart('cpu', (el, data) => {
  const rows = Object.keys(NODES).map(k => data.cpu.find(r => r.node === k));
  el.append(h('p', { class: 'ct' }, 'Mean CPU use'), legend([['b', 'Python', 'pt'], ['a', 'C++', 'pt']]));
  plot(el, rows.length * 38 + 52, (v, w, H) => {
    const L = w < 520 ? 146 : 150, R = w - 44, B = H - 48, x = lin(0, 1.1, L, R);
    for (const t of nice(0, 1.1, w < 520 ? 3 : 6)) v.append(s('line', { x1: x(t), x2: x(t), y1: 0, y2: B, stroke: css('--rule') }), s('text', { x: x(t), y: B + 20, 'text-anchor': 'middle' }, String(t)));
    v.append(s('text', { x: R, y: B + 42, 'text-anchor': 'end' }, 'Cores'));
    rows.forEach((r, i) => {
      const y = i * 38 + 20, tip = `${NODES[r.node]}\nPython ${fmt(r.maxn_py, 2)} cores\nC++ ${fmt(r.maxn_cpp, 2)} cores`;
      v.append(s('text', { x: 0, y: y + 5, class: 's' }, NODES[r.node]), s('line', { x1: x(r.maxn_cpp), x2: x(r.maxn_py), y1: y, y2: y, stroke: css('--mute'), 'stroke-width': 3 }));
      for (const [k, c] of [['maxn_py', 'b'], ['maxn_cpp', 'a']]) v.append(s('circle', { cx: x(r[k]), cy: y, r: 7, fill: ink(c), stroke: css('--paper'), 'stroke-width': 1.5, 'data-tip': tip }));
      v.append(s('text', { x: x(r.maxn_py) + 13, y: y + 5 }, fmt(r.maxn_py, 2)), s('text', { x: x(r.maxn_cpp) - 12, y: y + 5, 'text-anchor': 'end', stroke: css('--paper'), 'stroke-width': 5, 'paint-order': 'stroke' }, fmt(r.maxn_cpp, 2)));
    });
  });
  dataTable(el, ['Node', 'Python, MAXN', 'C++, MAXN', 'Python, 30 W', 'C++, 30 W'], rows.map(r => [NODES[r.node], ...[r.maxn_py, r.maxn_cpp, r.w30_py, r.w30_cpp].map(q => fmt(q, 2))]));
});
const PATHS = [['intra', 'One process, by pointer'], ['inter', 'One process, through DDS'], ['apart32', 'Two processes, 32 MB segment'], ['apart', 'Two processes, 0.5 MB segment']];
const hand = (el, data, edge, title) => {
  const med = a => [...a].sort((p, q) => p - q)[1];
  hbars(el, { title, max: 5, rows: PATHS.map(([p, label]) => {
    const r = data.handoff.filter(q => q.mode === 'MAXN' && q.edge === edge && q.path === p), sum = k => r.reduce((n, q) => n + q[k], 0), lost = sum('sent') - sum('delivered');
    return { label, note: lost ? `${lost} of ${fmt(sum('sent'))} lost` : 'none lost', bars: [{ v: med(r.map(q => q.p50)), c: 'a', t: fmt(med(r.map(q => q.p50)), 2) + ' ms' }] };
  }) });
};
chart('hand_l', (el, data) => hand(el, data, 'lidar', 'LiDAR cloud'));
chart('hand_c', (el, data) => hand(el, data, 'camera', 'Camera image, 2.76 MB'));
