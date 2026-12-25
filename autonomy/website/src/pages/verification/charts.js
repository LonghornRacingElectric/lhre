document.head.append(h('style', {}, '.f-mute{background:var(--mute)}')); // the light grey as a series colour: 'mute'
const KINDS = ['Acceleration', 'Skidpad', 'Autocross', 'Rules autocross', 'Extreme', 'FSG and FSI'];
const KIND_LABEL = { Autocross: 'Autocross, random', 'Rules autocross': 'Autocross, rule limits', Extreme: 'Extreme courses', 'FSG and FSI': 'FSG and FSI layouts' };
const gate = (el, data, key, title, max, limit) => {
  const rows = KINDS.map(k => ({ label: KIND_LABEL[k] || k, color: 'a', runs: data.gate.filter(r => r.kind === k) }));
  strip(el, { title, x: { label: 'm', min: 0, max }, refs: [{ x: limit, text: '' }],
    rows: rows.map(r => ({ ...r, values: r.runs.map(q => ({ v: q[key], tip: `${fmt(q[key], 3)} m\n${q.id}\n${q.day}` })) })) });
  dataTable(el, ['Course', 'Runs', 'Median (m)', 'Worst (m)'], rows.map(r => {
    const v = r.runs.map(q => q[key]).sort((a, b) => a - b), n = v.length;
    return [r.label, n, fmt((v[(n - 1) >> 1] + v[n >> 1]) / 2, 3), fmt(v[n - 1], 3)];
  }));
};
chart('cte', (el, data) => gate(el, data, 'cte', 'Largest cross-track error, limit 1.0 m', 1.05, 1));
chart('ekf', (el, data) => gate(el, data, 'ekf', 'Largest EKF position error, limit 0.5 m', .525, .5));

const FAULTS = [
  ['cmd_nan', 'NaN in the command'], ['odom_nan', 'NaN in the odometry'], ['odom_spike', 'One sample at 410 m/s'], ['geofence', 'Car leaves the fence'],
  ['controller_kill', 'Controller killed'], ['controller_pause', 'Controller frozen'], ['ekf_kill', 'EKF killed'], ['imu_drop', 'IMU stream cut'],
  ['wheel_drop', 'Wheel speeds cut'], ['lidar_drop', 'LiDAR stream cut'], ['mission_kill', 'Mission manager killed'], ['steer_freeze', 'Steering locked'],
];
chart('matrix', (el, data) => {
  const top = a => Math.max(...a), rows = FAULTS.map(([k, label]) => {
    const all = data.faults.filter(r => r.case === k);
    return { label, check: all[0].check, trip: top(all.map(r => r.trip)), limit: all[0].limit,
      cells: [3, 5, 8].map(t => { const q = all.filter(r => r.tier === t); return { n: q.length, share: top(q.map(r => r.stop / r.allowed)), stop: top(q.map(r => r.stop)), allowed: q[0].allowed, v: q[0].v }; }) };
  });
  plot(el, w => rows.length * (w < 620 ? 52 : 36) + 40, (v, w) => {
    const small = w < 620, rh = small ? 52 : 36, L = small ? 0 : 200, C = small ? (w - 92) / 3 : 150, right = L + 3 * C + 14;
    ['3 m/s', '5 m/s', '8 m/s'].forEach((t, j) => v.append(s('text', { x: L + j * C + C / 2, y: 18, 'text-anchor': 'middle' }, t)));
    v.append(s('text', { x: right, y: 18 }, small ? 'Trip (s)' : 'Slowest trip, limit (s)'));
    rows.forEach((r, i) => {
      const y = 30 + i * rh, cy = small ? y + 20 : y, ch = small ? 28 : rh - 4;
      v.append(s('text', { x: 0, y: small ? y + 14 : y + 21, class: 's' }, r.label));
      r.cells.forEach((c, j) => {
        const g = s('g', { 'data-tip': `${r.check}\nworst of ${c.n} runs\nstop ${fmt(c.stop, 2)} m\n${Math.round(c.share * 100)}% of the allowance` });
        g.append(s('rect', { x: L + j * C + 1, y: cy, width: C - 2, height: ch, fill: ink('a'), opacity: (.06 + .6 * Math.max(0, (c.share - .45) / .41) ** 2).toFixed(2) }),
          s('text', { x: L + j * C + C / 2, y: cy + ch / 2 + 5, 'text-anchor': 'middle', class: 's' }, Math.round(c.share * 100) + '%'));
        v.append(g);
      });
      v.append(s('text', { x: right, y: cy + ch / 2 + 5 }, small ? fmt(r.trip, 2) + ' of ' + fmt(r.limit, 2) : `${fmt(r.trip, 2)} of ${fmt(r.limit, 2)}   ${r.check}`));
    });
  });
  dataTable(el, ['Fault', 'Check', '3 m/s', '5 m/s', '8 m/s', 'Slowest trip (s)', 'Limit (s)'], rows.map(r => [r.label, r.check, ...r.cells.map(c => `${fmt(c.stop, 2)} m, ${Math.round(c.share * 100)}%`), fmt(r.trip, 3), fmt(r.limit, 2)]));
});

chart('machines', (el, data) => {
  const names = [...new Set(data.machines.map(r => r.computer))];
  const rows = names.map(n => ({ n, runs: data.machines.filter(r => r.computer === n) })).map(r => ({ ...r, speed: r.runs.reduce((a, q) => a + q.speed, 0) / r.runs.length })).sort((a, b) => b.speed - a.speed);
  strip(el, { x: { label: 'Deviation from the median lap of the course (ms)', min: -9, max: 5 }, rows: rows.map(r => ({ label: `${r.n}: ${fmt(r.speed, 2)}`, color: 'a', values: r.runs.map(q => ({ v: q.ms, tip: `${q.ms} ms\n${q.course}, lap ${fmt(q.lap, 3)} s` })) })) });
  dataTable(el, ['Computer', 'Speed against real time', 'Laps', 'Earliest (ms)', 'Latest (ms)'], rows.map(r => [r.n, fmt(r.speed, 2), r.runs.length, Math.min(...r.runs.map(q => q.ms)), Math.max(...r.runs.map(q => q.ms))]));
});

const NODE = { 'Safety monitor': 'Safety', 'Steering and speed controller': 'Pursuit', 'LiDAR cone detector': 'Cone detector', 'Position estimator': 'EKF', 'Camera and LiDAR fusion': 'Camera fusion' };
chart('mutation', (el, data) => {
  const rows = data.mutation.map(r => ({ name: NODE[r.program] || r.program, n: r.breaks_made, old: r.caught_by_old_tests, now: r.caught_by_new_tests })).sort((a, b) => a.old / a.n - b.old / b.n);
  const sum = k => rows.reduce((a, r) => a + r[k], 0);
  rows.push({ name: 'All nine nodes', n: sum('n'), old: sum('old'), now: sum('now') });
  el.append(legend([['b', 'Tests before', 'pt'], ['a', 'Tests now', 'pt']]));
  plot(el, rows.length * 38 + 52, (v, w, H) => {
    const small = w < 520, L = small ? 152 : 210, R = w - 48, B = H - 48, x = lin(0, 100, L, R), pc = (a, n) => 100 * a / n;
    for (const t of small ? [0, 50, 100] : [0, 20, 40, 60, 80, 100]) v.append(s('line', { x1: x(t), x2: x(t), y1: 0, y2: B, stroke: css('--rule') }), s('text', { x: x(t), y: B + 20, 'text-anchor': 'middle' }, t + '%'));
    rows.forEach((r, i) => {
      const y = i * 38 + 20, tip = `${r.name}, ${r.n} faults\nbefore ${r.old}\nnow ${r.now}`, a = x(pc(r.old, r.n)), b = x(pc(r.now, r.n));
      v.append(s('text', { x: 0, y: y + 5, class: 's' }, small ? r.name : `${r.name}, ${r.n}`), s('line', { x1: a, x2: b, y1: y, y2: y, stroke: css('--mute'), 'stroke-width': 3 }));
      for (const [q, c] of [[a, 'b'], [b, 'a']]) v.append(s('circle', { cx: q, cy: y, r: 7, fill: ink(c), stroke: css('--paper'), 'stroke-width': 1.5, 'data-tip': tip }));
      v.append(s('text', { x: a - 12, y: y + 5, 'text-anchor': 'end', stroke: css('--paper'), 'stroke-width': 5, 'paint-order': 'stroke' }, Math.round(pc(r.old, r.n)) + '%'), s('text', { x: b + 12, y: y + 5 }, Math.round(pc(r.now, r.n)) + '%'));
    });
  });
  dataTable(el, ['Node', 'Injected faults', 'Caught before', 'Caught now'], rows.map(r => [r.name, r.n, r.old, r.now]));
});

const COURSE = { 'turn4.5': 'Turns of 4.5 m', turn6: 'Turns of 6 m', autocross_s1: 'Autocross 1', autocross_s2: 'Autocross 2', autocross_s3: 'Autocross 3', autocross_s4: 'Autocross 4', autocross_s5: 'Autocross 5', amz_fsg: 'Germany', amz_fsi: 'Italy', skidpad: 'Skidpad' };
chart('loops', (el, data) => {
  const rows = data.loops.filter(r => r.vmax === 8).sort((a, b) => b.a0 - a.a0);
  el.append(h('p', { class: 'ct' }, 'Closed loop, ten courses'), legend([['b', 'Before', 'pt'], ['a', 'After', 'pt']]));
  plot(el, rows.length * 30 + 52, (v, w, H) => {
    const L = 124, R = w - 14, B = H - 48, x = lin(2, 6, L, R);
    for (const t of [2, 3, 4, 5, 6]) v.append(s('line', { x1: x(t), x2: x(t), y1: 0, y2: B, stroke: css(t === 3 ? '--ink-2' : '--rule'), 'stroke-dasharray': t === 3 ? '5 4' : null }), s('text', { x: x(t), y: B + 20, 'text-anchor': 'middle' }, String(t)));
    v.append(s('text', { x: R, y: B + 42, 'text-anchor': 'end' }, 'Peak lateral acceleration (m/s²)'));
    rows.forEach((r, i) => {
      const y = i * 30 + 16, tip = `${COURSE[r.course]}\nbefore ${fmt(r.a0, 2)} m/s²\nafter ${fmt(r.a1, 2)} m/s²`;
      v.append(s('text', { x: 0, y: y + 5, class: 's' }, COURSE[r.course]), s('line', { x1: x(r.a1), x2: x(r.a0), y1: y, y2: y, stroke: css('--mute'), 'stroke-width': 3 }));
      for (const [k, c] of [['a0', 'b'], ['a1', 'a']]) v.append(s('circle', { cx: x(r[k]), cy: y, r: 6.5, fill: ink(c), stroke: css('--paper'), 'stroke-width': 1.5, 'data-tip': tip }));
    });
  });
  dataTable(el, ['Course', 'Before (m/s²)', 'After (m/s²)', 'Lap before, over the shortest', 'Lap after'], rows.map(r => [COURSE[r.course], fmt(r.a0, 2), fmt(r.a1, 2), fmt(r.ratio0, 3), fmt(r.ratio1, 3)]));
});
chart('corner', (el, data) => xy(el, { title: 'Hairpin course in Gazebo', x: { label: 'Distance along the course (m)', min: 0, max: 202, ticks: [0, 50, 100, 150, 200] }, y: { label: 'Lateral acceleration (m/s²)', min: 0, max: 8 }, height: 352,
  series: [['before', 'Before', 'b'], ['after', 'After', 'a']].map(([k, name, color]) => ({ name, color, points: data.corner.filter(r => r.code === k).map(r => [r.s, r.a]) })), refs: [{ y: 3, text: '' }], notes: [{ x: 4, y: 3, text: 'limit 3 m/s²', dx: 0, dy: -8 }] }));

const ENDS = [['left_course', 'Left the course', 'b'], ['cone_hit', 'Hit a cone', 'd'], ['stopped', 'Stood still', 'a'], ['safe_stop', 'Safe stop', 'm'], ['other', 'Other', 'mute']];
const random = (set, title) => (el, data) => {
  const rows = ['before', 'now'].map(v => ({ v, q: data.random.find(r => r.set === set && r.version === v) }));
  const ends = ENDS.filter(([k]) => rows.some(r => r.q[k]));
  const pc = (n, q) => fmt(100 * n / q.runs, 1) + '%';
  hbars(el, { title, legend: ends.map(([, name, c]) => [c, name]),
    rows: rows.map(({ v, q }) => {
      const bad = ends.reduce((n, [k]) => n + q[k], 0);
      return { label: v === 'now' ? 'After' : 'Before', bars: [{ t: pc(bad, q), parts: ends.filter(([k]) => q[k]).map(([k, , c]) => ({ v: q[k], c })),
        tip: `${fmt(q.runs)} runs\n` + ends.map(([k, name]) => `${name}: ${fmt(q[k])}`).join('\n') }] };
    }),
    table: { head: ['Outcome', 'Before', 'After'], rows: [['Clean', ...rows.map(r => fmt(r.q.ok))], ...ends.map(([k, name]) => [name, ...rows.map(r => fmt(r.q[k]))])] } });
};
chart('randomclean', random('clean', 'No fault'));
chart('randomfault', random('faults', 'Up to four random faults'));
