/* Colors: a = front axle, or the adopted setting. b = rear axle. c = roll or steering. d = pitch, or drive torque. m = the reference. */
chart('camber', (el, data) => xy(el, {
  title: 'Camber change of the left wheel',
  x: { label: 'Heave (mm)', min: -32, max: 32, ticks: [-30, -15, 0, 15, 30] }, y: { label: 'Camber (deg)', min: -1.2, max: 1.2, ticks: [-1, -.5, 0, .5, 1] },
  series: [
    { name: 'Front', color: 'a', dots: false, points: data.kc.heave.map(r => [r[0], r[1]]) },
    { name: 'Rear', color: 'b', dots: false, points: data.kc.heave.map(r => [r[0], r[2]]) },
  ],
}));
chart('loads', (el, data) => xy(el, {
  title: 'Vertical load of each wheel in roll',
  x: { label: 'Body roll (deg)', min: -.8, max: .8, ticks: [-.75, -.5, -.25, 0, .25, .5, .75] }, y: { label: 'Load (N)', min: 0, max: 1100, ticks: [0, 250, 500, 750, 1000] },
  series: [
    { name: 'Front right', color: 'a', dots: false, points: data.kc.roll.map(r => [r[0], r[2]]) },
    { name: 'Front left (dashed)', color: 'a', dash: true, dots: false, points: data.kc.roll.map(r => [r[0], r[1]]) },
    { name: 'Rear right', color: 'b', dots: false, points: data.kc.roll.map(r => [r[0], r[4]]) },
    { name: 'Rear left (dashed)', color: 'b', dash: true, dots: false, points: data.kc.roll.map(r => [r[0], r[3]]) },
  ],
}));
chart('damper', (el, data) => xy(el, {
  x: { label: 'Shaft velocity (m/s)', min: -.26, max: .26, ticks: [-.2, -.1, 0, .1, .2] }, y: { label: 'Force (N)', min: -400, max: 620, ticks: [-400, -200, 0, 200, 400, 600] },
  series: [
    { name: 'TTX25 table', color: 'a', width: 2.6, dots: false, points: data.damper.map(r => [r.v, r.f]) },
    { name: 'Old front, 850 N·s/m', color: 'm', dash: true, points: [[-.25, -212.5], [.25, 212.5]], dots: false },
    { name: 'Old rear, 1,300 N·s/m', color: 'b', dash: true, points: [[-.25, -325], [.25, 325]], dots: false },
  ],
}));
chart('springs', (el, data) => xy(el, {
  title: 'Rear spring length against the start',
  x: { label: 'Time (s)', min: 0, max: 52 }, y: { label: 'Change (mm)', min: -20, max: 12, ticks: [-20, -15, -10, -5, 0, 5, 10] },
  series: [
    { name: 'Left rear (dashed)', color: 'b', dash: true, dots: false, points: data.tilt.map(r => [r[0], r[3]]) },
    { name: 'Right rear', color: 'b', dots: false, points: data.tilt.map(r => [r[0], r[4]]) },
  ],
}));
chart('tilt', (el, data) => xy(el, {
  title: 'Body angles',
  x: { label: 'Time (s)', min: 0, max: 52 }, y: { label: 'Angle (deg), nose up is negative', min: -1, max: 1.25, ticks: [-1, -.5, 0, .5, 1] },
  series: [
    { name: 'Roll', color: 'c', dots: false, points: data.tilt.map(r => [r[0], r[2]]) },
    { name: 'Pitch', color: 'd', dots: false, points: data.tilt.map(r => [r[0], r[1]]) },
  ],
}));
chart('ackradius', (el, data) => {
  const band = k => data.ackermann.radius.map(r => ({ x: r.R, y: r[k][0], lo: r[k][1], hi: r[k][2] }));
  xy(el, {
    title: 'Grip against parallel steering',
    x: { label: 'Corner radius (m)', min: 3, max: 15.5, ticks: [3.5, 4.5, 6, 8, 15] }, y: { label: 'Lateral grip (%)', min: -15, max: 12, ticks: [-15, -10, -5, 0, 5, 10] },
    series: [
      { color: 'a', band: true, line: false, dots: false, points: band('p50') }, { color: 'm', band: true, line: false, dots: false, points: band('m50') },
      { name: '+50 % Ackermann', color: 'a', points: band('p50').map(p => [p.x, p.y]) }, { name: '−50 % (anti)', color: 'm', points: band('m50').map(p => [p.x, p.y]) },
    ],
    table: { head: ['Radius (m)', '+50 % (range)', '−50 % (range)'], rows: data.ackermann.radius.map(r => [r.R, `${r.p50[0]} (${r.p50[1]} to ${r.p50[2]})`, `${r.m50[0]} (${r.m50[1]} to ${r.m50[2]})`]) },
  });
});
chart('ackworst', (el, data) => hbars(el, {
  title: 'Worst shortfall over all conditions',
  rows: data.ackermann.worst.map(r => ({ label: r.law, bars: [{ v: r.v, c: r.robust ? 'a' : 'm', t: r.v.toFixed(1) + ' %' }] })),
}));
chart('lapay', (el, data) => xy(el, {
  title: 'Lateral acceleration', height: w => w < 520 ? 250 : 270,
  x: { min: 0, max: 82 }, y: { label: 'm/s²', min: -7, max: 7, ticks: [-6, -3, 0, 3, 6] },
  series: [
    { name: 'IMU, with sensor noise', color: 'm', width: 1.2, dots: false, points: data.lap.map(r => [r[0], r[2]]) },
    { name: 'Speed times yaw rate', color: 'a', dots: false, points: data.lap.map(r => [r[0], r[3]]) },
  ], table: null,
}));
chart('laproll', (el, data) => xy(el, {
  title: 'Body angles', height: w => w < 520 ? 250 : 270,
  x: { min: 0, max: 82, label: 'Time (s)' }, y: { label: 'deg', min: -.8, max: .8, ticks: [-.6, -.3, 0, .3, .6] },
  series: [
    { name: 'Roll', color: 'c', dots: false, points: data.lap.map(r => [r[0], r[4]]) },
    { name: 'Pitch', color: 'd', dots: false, points: data.lap.map(r => [r[0], r[5]]) },
  ], table: null,
}));
chart('stepcost', (el, data) => xy(el, {
  title: 'Plant step in the closed loop',
  x: { label: 'Change of steering angle (mrad)', min: -.4, max: 5.4, ticks: [0, 1, 2, 3, 4, 5], fmt: i => data.stepcost[i].bin }, y: { label: 'Wall time (ms)', min: 0, max: 215, ticks: [0, 50, 100, 150, 200] },
  series: [{ color: 'c', line: false, dots: true, r: 5.5, points: data.stepcost.map((r, i) => ({ x: i, y: r.mean, lo: r.p10, hi: r.p90, tip: `${r.mean} ms on average\n${r.n.toLocaleString('en-US')} steps, median ${r.p50} ms` })) }],
  table: { head: ['Change (mrad)', 'Steps', 'Mean (ms)', '10th to 90th percentile (ms)'], rows: data.stepcost.map(r => [r.bin, r.n, r.mean, `${r.p10} to ${r.p90}`]) },
}));
chart('feeds', el => hbars(el, {
  title: 'Evaluations by input feed',
  rows: [
    { label: 'Hold both inputs (adopted)', bars: [{ v: 208.1, c: 'a', t: '208' }] },
    { label: 'Ramp the pedals', note: '51 mm of pose error', bars: [{ v: 201.8, c: 'm', t: '202' }] },
    { label: 'Ramp the steering', note: '261 mm', bars: [{ v: 117.3, c: 'm', t: '117' }] },
    { label: 'Ramp both', note: '211 mm', bars: [{ v: 84.3, c: 'm', t: '84' }] },
  ],
}));
chart('jacobian', (el, data) => xy(el, {
  title: 'Evaluations by Jacobian age',
  x: { label: 'Largest age (internal steps)', log: true, min: 45, max: 1150, ticks: [51, 100, 200, 500, 1000], fmt: t => t.toLocaleString('en-US') }, y: { label: 'Evaluations per 20 ms', min: 0, max: 225, ticks: [0, 50, 100, 150, 200] },
  series: [
    { name: 'All', color: 'a', points: data.jacobian.map(r => [r.age, r.evals]) },
    { name: 'For rebuilds', color: 'm', points: data.jacobian.map(r => [r.age, +(49 * r.jac).toFixed(1)]) },
  ],
  refs: [{ x: 500, text: 'adopted', left: true }],
}));
chart('limiting', el => hbars(el, {
  title: 'What limits the internal step',
  rows: [
    { label: 'Steering command filter', bars: [{ v: 58.8, c: 'c', t: '59 %' }] },
    { label: 'Rear upright joints', bars: [{ v: 35.1, c: 'b', t: '35 %' }] },
    { label: 'Motor torque lag', bars: [{ v: 4.1, c: 'd', t: '4 %' }] },
    { label: 'All other states', bars: [{ v: 2, c: 'm', t: '2 %' }] },
  ],
}));
chart('speed', el => hbars(el, {
  ref: { v: 20, text: 'real time' },
  rows: [
    { label: 'As exported by OpenModelica', bars: [{ v: 140.9, c: 'm', t: '140.9 ms' }] },
    { label: 'Reused LU factors', note: '2.70x', bars: [{ v: 52.2, c: 'a', t: '52.2 ms' }] },
    { label: 'And Jacobian kept for 500 steps (adopted)', note: '3.25x', bars: [{ v: 43.3, c: 'a', t: '43.3 ms' }] },
    { label: 'And tolerance 1e-5 (rejected)', note: '3.94x', bars: [{ v: 35.8, c: 'm', t: '35.8 ms' }] },
  ],
}));
chart('throughput', (el, data) => xy(el, {
  title: 'Throughput',
  x: { label: 'Runs at once', min: 0, max: 13, ticks: [1, 4, 8, 12] }, y: { label: 'Missions per hour', min: 0, max: 30, ticks: [0, 10, 20, 30] },
  series: [{ color: 'a', points: data.parallel.rate }],
}));
chart('isolation', (el, data) => xy(el, {
  title: 'Estimator error of each run',
  x: { label: 'Runs at once', min: 0, max: 13, ticks: [1, 4, 8, 12] }, y: { label: 'Largest position error (m)', min: 0, max: .14, ticks: [0, .04, .08, .12] },
  series: [{ color: 'a', line: false, dots: true, r: 4, points: data.parallel.error }],
}));
