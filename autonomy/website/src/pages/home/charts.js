/* the three events: the cones of the real layouts */
const dots = (el, pts, box, height) => plot(el, height, (v, w, H) => {
  const k = Math.min(w / (box[2] - box[0]), H / (box[3] - box[1]));
  const ox = (w - k * (box[2] - box[0])) / 2, oy = (H - k * (box[3] - box[1])) / 2;
  for (const [x, y, c] of pts) v.append(s('circle', { cx: ox + (x - box[0]) * k, cy: H - oy - (y - box[1]) * k, r: w < 330 ? 1.9 : 2.3, class: 'k' + c }));
});
const bounds = (p, m) => [Math.min(...p.map(q => q[0])) - m, Math.min(...p.map(q => q[1])) - m, Math.max(...p.map(q => q[0])) + m, Math.max(...p.map(q => q[1])) + m];
const accel = []; // 75 m between the lines, 4.9 m wide, a cone every 2 m; turned to fit
const put = (x, c) => { for (const y of [2.6, -2.6]) { const q = .56, k = c === 's' ? (y > 0 ? 'b' : 'y') : 'o'; accel.push([x * Math.cos(q) - y * Math.sin(q), x * Math.sin(q) + y * Math.cos(q), k]); } };
for (let x = -7; x < -1; x += 2) put(x, 's');
for (const x of [-1, 1, 74, 76]) put(x, 'o');
for (let x = 3; x < 74; x += 2) put(x, 's');
for (let x = 78; x < 98; x += 2) put(x, 'o');
chart('ev-accel', el => dots(el, accel, bounds(accel, 1), 250));
chart('ev-skid', (el, d) => dots(el, d.events.skid, bounds(d.events.skid, 1), 250));
chart('ev-auto', (el, d) => dots(el, d.events.auto, bounds(d.events.auto, 1), 250));

/* speed and steering over one lap: two strips on one time axis */
chart('drive', (el, d) => {
  el.append(legend([['b', 'Command', 'ln'], ['a', 'Measured', 'ln']]));
  plot(el, w => w < 560 ? 340 : 360, (v, w, H) => {
    const L = 46, R = w - 6, T = d.lap.T, X = lin(0, T, L, R), mid = H * .47;
    const strip = (top, bottom, lo, hi, ticks, name, cmd, got) => {
      const Y = lin(lo, hi, bottom, top);
      v.append(s('text', { x: 0, y: top - 12, class: 's' }, name));
      for (const t of ticks) v.append(s('line', { x1: L, x2: R, y1: Y(t), y2: Y(t), stroke: ink('rule') }), s('text', { x: L - 10, y: Y(t) + 5, 'text-anchor': 'end' }, String(t).replace('-', '\u2212')));
      v.append(path(cmd.map(([t, y]) => [X(t), Y(y)]), ink('b'), 2), got.length ? path(got.map(([t, y]) => [X(t), Y(y)]), ink('a'), 2) : '');
    };
    strip(24, mid - 14, 0, 8, [0, 2, 4, 6, 8], 'Speed (m/s)', d.lap.vc, d.lap.v);
    strip(mid + 34, H - 30, -25, 15, [-20, -10, 0, 10], 'Steering angle (degrees)', d.lap.sc, []);
    for (let t = 0; t <= T; t += w < 560 ? 20 : 10) v.append(s('text', { x: X(t), y: H - 6, 'text-anchor': 'middle' }, t ? t + ' s' : '0'));
  });
});

/* camera and LiDAR on the same picture */
for (const box of $$('.compare')) $('input', box).addEventListener('input', e => box.style.setProperty('--x', e.target.value + '%'));
