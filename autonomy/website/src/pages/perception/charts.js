document.head.append(h('style', {}, '.f-mute{background:var(--mute)}')); // the light grey as a series colour: 'mute'
const clip = (id, x, y, width, height) => { const c = s('clipPath', { id }); c.append(s('rect', { x, y, width, height })); return c; };
const halo = { style: 'paint-order:stroke', stroke: '#04121a', 'stroke-width': 5, 'stroke-linejoin': 'round' };
const inCone = (dx, z, h = .325, w = .228) => z > 0 && z < h && Math.abs(dx) < w / 2 * (1 - z / h);

chart('scan', (el, data) => {
  const D = 180 / Math.PI, H = 1.06, win = [[1, '0.1 s'], [5, '0.5 s'], [20, '2 s']];
  const cones = [[-4.2, 6], [.2, 10], [4.2, 15]].map(([a, r]) => ({ a, r, e: z => Math.atan2(z - H, r) * D, half: Math.atan2(.114, r) * D }));
  const on = p => cones.find(c => { const z = H + c.r * Math.tan(p[1] / D); return inCone((p[0] - c.a) / D * c.r, z); });
  plot(el, w => w < 620 ? Math.round(w * 11.4 / 13 + 26) * 3 : Math.round((w - 32) / 3 * 11.4 / 13 + 26), (v, w, HH) => {
    const n = w < 620 ? 1 : 3, pw = (w - 16 * (n - 1)) / n, ph = pw * 11.4 / 13, k = pw / 13;
    win.forEach(([f, name], i) => {
      const ox = n === 1 ? 0 : i * (pw + 16), oy = (n === 1 ? i * (ph + 26) : 0) + 22, X = a => ox + (a + 6.5) * k, Y = e => oy + (.4 - e) * k;
      const id = `scan${i}`;
      v.append(clip(id, ox, oy, pw, ph));
      const g = s('g', { 'clip-path': `url(#${id})` });
      g.append(s('rect', { x: ox, y: oy, width: pw, height: ph, fill: '#04121a' }), s('line', { x1: ox, x2: ox + pw, y1: Y(0), y2: Y(0), stroke: ink('rule') }));
      const count = new Map(cones.map(c => [c, 0]));
      for (const p of data.scan) {
        if (p[2] >= f) continue;
        const c = on(p);
        if (c) count.set(c, count.get(c) + 1);
        g.append(s('circle', { cx: X(p[0]).toFixed(1), cy: Y(p[1]).toFixed(1), r: c ? 2.6 : i === 2 ? 1 : 1.4, fill: c ? ink('b') : '#bcd6e2', opacity: c ? 1 : i === 2 ? .55 : .75 }));
      }
      for (const c of cones) g.append(s('path', { d: `M${X(c.a - c.half)} ${Y(c.e(0))}L${X(c.a)} ${Y(c.e(.325))}L${X(c.a + c.half)} ${Y(c.e(0))}Z`, fill: 'none', stroke: ink('b'), 'stroke-width': 1.4 }),
        s('text', { x: X(c.a), y: Y(c.e(.325)) - 9, 'text-anchor': 'middle', class: 's', ...halo }, `${count.get(c)}`),
        s('text', { x: X(c.a), y: Math.min(Y(c.e(0)) + 19, oy + ph - 6), 'text-anchor': 'middle', ...halo }, `${c.r} m`));
      v.append(s('text', { x: ox, y: oy - 8, class: 's' }, `${name}, ${fmt(f * 20000)} beams`), g);
    });
  });
});

/* Points on a real small cone, seen from the sensor: columns are ranges, rows are windows. */
chart('cones', (el, data) => {
  const win = [[.1, '0.1 s'], [.5, '0.5 s'], [5, '5 s']];
  plot(el, w => w < 560 ? 330 : 480, (v, w, H) => {
    const L = 46, T = 26, cw = (w - L) / 4, ch = (H - T) / 3, half = w < 560 ? .17 : .28, k = Math.min(cw * .46 / half, (ch - 12) / .37);
    data.cone.forEach((c, j) => {
      const cx = L + (j + .5) * cw;
      v.append(s('text', { x: cx, y: 14, 'text-anchor': 'middle', class: 's' }, `${fmt(c.r, 1)} m`));
      win.forEach(([t, name], i) => {
        const gy = T + (i + 1) * ch - 12, X = y => cx + y * k, Y = z => gy - z * k;
        if (!j) v.append(s('text', { x: 0, y: gy - .16 * k + 5, class: 's' }, name));
        v.append(s('line', { x1: cx - cw * .46, x2: cx + cw * .46, y1: gy, y2: gy, stroke: ink('rule') }),
          s('path', { d: `M${X(-.114)} ${Y(0)}L${X(-.012)} ${Y(.325)}H${X(.012)}L${X(.114)} ${Y(0)}Z`, fill: 'rgba(255,255,255,.04)', stroke: ink('ink-2'), 'stroke-width': 1 }));
        let n = 0;
        for (const p of c.p) {
          if (p[3] >= t || p[2] === 2 || (p[2] !== 1 && Math.abs(p[0]) > half)) continue;
          if (p[2] === 1) n++;
          v.append(s('circle', { cx: X(p[0]).toFixed(1), cy: Y(p[1]).toFixed(1), r: p[2] === 1 ? (w < 560 ? 1.8 : 2.6) : 1.3, fill: p[2] === 1 ? ink('b') : '#7f98a4', opacity: p[2] === 1 ? .95 : .6 }));
        }
        v.append(s('text', { x: cx + cw * .44, y: Y(.27), 'text-anchor': 'end', class: 's' }, String(n)));
      });
    });
  });
});

const hitChart = (cone, title) => (el, data) => {
  const q = l => data.hits.filter(r => r.cone === cone && r.light === l && +r.range > 3.5 && +r.tilt > 0).map(r => ({ x: +r.range, y: +r.points, tip: `${fmt(+r.points, 2)} points per frame\n${fmt(+r.range, 1)} m, ${l === 'garage' ? 'garage' : 'overcast'}\nmodel ${fmt(+r.model_6cm, 2)} to ${fmt(+r.model_3cm, 2)}` }));
  xy(el, { title, x: { label: 'Range (m)', min: 3, max: 19 }, y: { label: 'Points per 0.1 s frame', log: true, min: .1, max: 25 },
    series: [{ name: 'Model', color: 'c', band: true, dots: false, width: 2, points: data.hitmodel[cone].map(([x, lo, hi]) => ({ x, y: lo, lo, hi })) }, { name: 'Garage', color: 'a', points: q('garage'), line: false }, { name: 'Outdoors, overcast', color: 'b', points: q('outdoors'), line: false }],
    table: { head: ['Light', 'Range (m)', 'Points', 'Frames hit (%)', 'Model, 0.06 m', 'Model, 0.03 m'], rows: data.hits.filter(r => r.cone === cone && +r.range > 3.5 && +r.tilt > 0).map(r => [r.light, fmt(+r.range, 2), r.points, r.hit_pct, r.model_6cm, r.model_3cm]) } });
};
chart('hits-small', hitChart('small', 'Small cone, 325 mm'));
chart('hits-large', hitChart('large', 'Large cone, 505 mm'));

chart('poisson', (el, data) => xy(el, {
  title: 'One frame', x: { label: 'Mean points per frame', min: 0, max: 5 }, y: { label: 'Frames with a point (%)', min: 0, max: 100 },
  series: [{ name: 'Poisson, 1 \u2212 exp(\u2212\u03bb)', color: 'c', dots: false, width: 3, points: Array.from({ length: 101 }, (_, i) => [i * .05, 100 * (1 - Math.exp(-i * .05))]) },
    { name: 'Recordings', color: 'b', line: false, points: data.hits.filter(r => +r.points < 5).map(r => ({ x: +r.points, y: +r.hit_pct, tip: `${r.hit_pct}% of frames\n${r.cone} cone, ${fmt(+r.range, 1)} m, ${r.light}` })) }],
  table: null,
}));
chart('match', (el, data) => xy(el, {
  title: 'Five frames, detector output', x: { label: 'Range (m)', min: 7, max: 19 }, y: { label: 'Scans with a match (%)', min: 0, max: 100 },
  series: [{ name: 'Poisson, 3 or more points', color: 'c', width: 3, dots: false, points: data.match.map(r => [r.r, (r.plo + r.phi) / 2]) },
    { name: 'Detector', color: 'a', line: false, points: data.match.map(r => ({ x: r.r, y: (r.lo + r.hi) / 2, lo: r.lo, hi: r.hi, tip: `${r.lo === r.hi ? r.lo : `${r.lo} to ${r.hi}`}% of scans\n${fmt(r.r, 1)} m` })) }],
  table: { head: ['Range (m)', 'Detector (%)', 'Poisson (%)'], rows: data.match.map(r => [fmt(r.r, 1), r.lo === r.hi ? r.lo : `${r.lo} to ${r.hi}`, r.plo === r.phi ? r.plo : `${r.plo} to ${r.phi}`]) },
}));

chart('deskew', (el, data) => {
  const D = data.deskew, x0 = 1.9, x1 = 7.1, y0 = -2.1, y1 = 4.3, r = (y1 - y0) / (x1 - x0);
  const side = [['raw', 'Every point at the pose of the first point'], ['fix', 'Each point at its own pose']];
  plot(el, w => w < 620 ? 2 * Math.round(w * r + 34) : Math.round((w - 20) / 2 * r + 30), (v, w) => {
    const n = w < 620 ? 1 : 2, pw = (w - 20 * (n - 1)) / n, k = pw / (x1 - x0), ph = pw * r;
    side.forEach(([key, name], i) => {
      const ox = n === 1 ? 0 : i * (pw + 20), oy = 24 + (n === 1 ? i * (ph + 34) : 0), X = x => ox + (x - x0) * k, Y = y => oy + (y1 - y) * k;
      v.append(clip('dk' + i, ox, oy, pw, ph));
      const g = s('g', { 'clip-path': `url(#dk${i})` });
      g.append(s('rect', { x: ox, y: oy, width: pw, height: ph, fill: '#04121a' }));
      g.append(path(D.poses.map(p => [X(p[0]), Y(p[1])]), ink('rule'), 2));
      for (const p of D.poses) g.append(s('path', { d: `M${X(p[0])} ${Y(p[1])}l${14 * Math.cos(p[2] - 2.75)} ${-14 * Math.sin(p[2] - 2.75)}M${X(p[0])} ${Y(p[1])}l${14 * Math.cos(p[2] + 2.75)} ${-14 * Math.sin(p[2] + 2.75)}`, stroke: ink('ink-2'), 'stroke-width': 2, fill: 'none' }));
      for (const c of D.cones) g.append(s('circle', { cx: X(c[0]), cy: Y(c[1]), r: .114 * k, fill: 'rgba(255,255,255,.12)', stroke: '#fff', 'stroke-width': 1.4 }));
      for (const p of D[key]) g.append(s('circle', { cx: X(p[0]).toFixed(1), cy: Y(p[1]).toFixed(1), r: 2.3, fill: ink(i ? 'a' : 'b'), opacity: .9 }));
      g.append(s('path', { d: `M${X(x1) - 16 - k} ${Y(y0) - 16}h${k}`, stroke: '#fff', 'stroke-width': 2 }), s('text', { x: X(x1) - 16 - k / 2, y: Y(y0) - 23, 'text-anchor': 'middle' }, '1 m'));
      v.append(s('text', { x: ox, y: oy - 8, class: 's' }, name), g);
    });
  });
});

/* A standing car before a rise of 5%: five scans from the side, and the cone map after 2 s with each ground. */
chart('rise', (el, data) => {
  const d = data.rise, returns = (name, color, k) => ({ name, color, points: d.points.filter(p => p[2] === k), line: false, dots: true, r: k ? 2.2 : 1.7 });
  xy(el, { x: { label: 'Distance ahead of the rear axle (m)', min: 1, max: 20 }, y: { label: 'Height (m)', min: -.1, max: 1, ticks: [0, .2, .4, .6, .8, 1] },
    series: [returns('Road', 'mute', 0), returns('Road that passes the height cut', 'a', 1), returns('Cone', 'b', 2),
      { name: 'Plane', color: 'c', points: d.plane, dots: false, dash: true }, { name: 'Plane and height grid', color: 'm', points: d.ground, dots: false }] });
});
const riseMap = (key, title) => (el, data) => {
  const d = data.rise, real = p => d.cones.some(c => Math.hypot(c[0] - p[0], c[1] - p[1]) < .5), W = 21.5;
  el.append(h('p', { class: 'ct' }, `${title}: ${d[key].filter(real).length} cones, ${d[key].filter(p => !real(p)).length} false`));
  plot(el, w => Math.round(w * 14.5 / W), (v, w) => {
    const k = w / W, x = m => (m + 1.5) * k, y = m => (7.25 - m) * k;
    v.style.overflow = 'hidden';
    v.append(s('line', { x1: x(6.55), x2: x(6.55), y1: 0, y2: 14.5 * k, stroke: css('--ink-2'), 'stroke-dasharray': '5 4' }), s('text', { x: x(6.55) + 7, y: y(3.6) }, 'climb starts'));
    for (const c of d.cones) if (c[0] > -1.2) v.append(s('circle', { cx: x(c[0]), cy: y(c[1]), r: Math.max(5, .42 * k), fill: 'none', stroke: ink('b'), 'stroke-width': 1.6 }));
    for (const p of d[key]) v.append(s('circle', { cx: x(p[0]), cy: y(p[1]), r: Math.max(2.2, .15 * k), fill: ink(real(p) ? 'b' : 'a') }));
    v.append(s('path', { d: `M${x(2.4)} ${y(0)}L${x(-.6)} ${y(.65)}V${y(-.65)}Z`, fill: css('--ink') }));
  });
};
chart('risebefore', riseMap('before', 'Plane alone'));
chart('riseafter', riseMap('after', 'With the height grid'));

chart('sides', el => {
  plot(el, w => w < 520 ? 300 : 320, (v, w, H) => {
    const n = w < 520 ? 7 : 11, dx = (w - 40) / (n - 1), gap = Math.min(dx * 1.5, 84), X = i => 20 + i * dx;
    const row = (y, veto, title) => {
      v.append(s('text', { x: 0, y: y - 18, class: 's' }, title));
      const a = y + 6, b = a + gap;
      for (let i = 0; i < n; i++) {
        for (const yy of [a, b]) if (i < n - 1) v.append(s('line', { x1: X(i), x2: X(i + 1), y1: yy, y2: yy, stroke: ink('ink-2'), 'stroke-width': 2 }));
        if (!veto && i === 0) v.append(s('line', { x1: X(i), x2: X(i), y1: a, y2: b, stroke: ink('b'), 'stroke-width': 3 }));
        if (veto && i === 0) v.append(s('line', { x1: X(i), x2: X(i), y1: a, y2: b, stroke: ink('ink-2'), 'stroke-width': 1.5, 'stroke-dasharray': '4 5' }));
      }
      for (let i = 0; i < n; i++) v.append(s('circle', { cx: X(i), cy: a, r: 7, fill: ink('cone-l') }), s('circle', { cx: X(i), cy: b, r: 7, fill: ink(veto ? 'cone-r' : 'cone-l') }),
        veto ? '' : s('circle', { cx: X(i), cy: b, r: 12, fill: 'none', stroke: ink('b'), 'stroke-width': 2 }));
      v.append(s('text', { x: X(0) + 14, y: (a + b) / 2 + 5 }, veto ? '3.0 m, refused: votes +20 and \u221218 oppose' : '3.0 m, one link joins both boundaries, sum +2'));
    };
    row(24, false, 'Links by length alone: 20 of 40 cones on the wrong side');
    row(24 + H / 2, true, 'With the veto: 0 of 40');
  });
});

chart('mount', (el, data) => {
  const S = [-.94, 1.06], nose = 1.005, C = data.car, d = Math.PI / 180;
  const poly = (list, X, Y) => list.map(c => 'M' + c.map(p => `${X(p[0]).toFixed(1)} ${Y(p[1]).toFixed(1)}`).join('L') + 'Z').join('');
  const cone = (X, Y, x) => s('path', { d: `M${X(x - .114)} ${Y(0)}L${X(x)} ${Y(.325)}L${X(x + .114)} ${Y(0)}Z`, fill: ink('cone-o') });
  el.append(h('p', { class: 'ct' }, 'Side, to scale'));
  plot(el, w => w < 520 ? 130 : Math.round(w / 18.8 * 1.5 + 62), (v, w, H) => {
    const far = w < 520 ? 11.5 : 17.2, k = w / (far + 2.1), g = H - 40, X = x => (x + 2.05) * k, Y = z => g - z * k, ray = a => [S[0] + S[1] / Math.tan(a * d), 0];
    const band = [ray(6), ray(2)].map(p => p[0]), cut = z => Math.max(0, S[1] - (far + .05 - S[0]) * Math.tan(z * d));
    v.append(s('path', { d: `M${X(S[0])} ${Y(S[1])}L${X(Math.min(band[0], far + .05))} ${Y(band[0] > far ? cut(6) : 0)}L${X(far + .05)} ${Y(0)}L${X(far + .05)} ${Y(cut(2))}Z`, fill: ink('a'), opacity: .22 }));
    v.append(s('line', { x1: 0, x2: w, y1: g, y2: g, stroke: ink('ink-2') }));
    v.append(s('line', { x1: X(S[0]), y1: Y(S[1]), x2: X(nose + 1.33), y2: g, stroke: ink('b'), 'stroke-width': 2 }));
    if (far > 16) v.append(s('line', { x1: X(S[0]), y1: Y(S[1]), x2: X(nose + 15.4), y2: g, stroke: ink('a'), 'stroke-width': 2 }));
    v.append(s('path', { d: poly(C.side, X, Y), 'fill-rule': 'evenodd', fill: ink('mute') }), s('circle', { cx: X(S[0]), cy: Y(S[1]), r: 4.5, fill: ink('b') }));
    for (const m of [5, 10, 15]) if (nose + m < far) v.append(cone(X, Y, nose + m), s('text', { x: X(nose + m), y: g + 18, 'text-anchor': 'middle' }, `${m} m`));
    v.append(s('text', { x: X(nose + 1.33), y: g + 18, 'text-anchor': 'middle', class: 's' }, '1.33 m'));
    if (far > 16) v.append(s('text', { x: X(9.2), y: Y(1.02), class: 's' }, 'Densest band, lands at 15.4 m'));
    v.append(s('text', { x: X(far) - 2, y: g + 36, 'text-anchor': 'end' }, 'Distance past the nose tip'));
  });
  el.append(h('p', { class: 'ct', style: 'margin-top:18px' }, 'Plan: ground that no beam reaches'));
  plot(el, w => Math.round(w / (w < 620 ? 7.4 : 12) * 5), (v, w, H) => {
    const k = w / (w < 620 ? 7.4 : 12), X = x => (x + (w < 620 ? 3.6 : 5.4)) * k, Y = y => H / 2 - y * k;
    const ring = [...C.ring].sort((a, b) => a[0] - b[0]).map(([p, r]) => [S[0] + r * Math.cos(p * d), r * Math.sin(p * d)]);
    v.append(clip('planclip', 0, 0, w, H), s('path', { 'clip-path': 'url(#planclip)', d: 'M' + [[S[0], 0], ...ring].map(p => `${X(p[0]).toFixed(1)} ${Y(p[1]).toFixed(1)}`).join('L') + 'Z', fill: ink('b'), opacity: .22, stroke: ink('b'), 'stroke-width': 1.5 }));
    v.append(s('path', { d: poly(C.plan, X, Y), 'fill-rule': 'evenodd', fill: ink('mute') }), s('circle', { cx: X(S[0]), cy: Y(0), r: 5, fill: ink('b') }));
    v.append(s('line', { x1: X(nose), x2: X(nose + 1.33), y1: Y(0), y2: Y(0), stroke: ink('head'), 'stroke-width': 2 }), s('text', { x: X(nose + 1.33) + 10, y: Y(0) + 5, class: 's' }, '1.33 m'));
    v.append(s('text', { x: X(S[0] + .1), y: Y(2.2), class: 's', 'text-anchor': 'middle' }, 'Sensor'), s('line', { x1: X(S[0]), x2: X(S[0]), y1: Y(2.1), y2: Y(.08), stroke: ink('ink-2') }));
  });
});

const voteChart = (key, title) => (el, data) => {
  el.append(h('p', { class: 'ct' }, title), h('ul', { class: 'legend' }, [['cone-l', 'Blue'], ['cone-r', 'Yellow']].map(([c, name]) => h('li', {}, h('i', { class: 'ln', style: `background:${ink(c)}` }), name)), h('li', {}, 'Dashed: one region per cone')));
  xy(el, { x: { label: 'Range (m)', min: 2, max: 20 }, y: { label: 'Sightings with a right color vote (%)', min: 0, max: 100 },
  refs: [{ x: 6.1, text: '' }],
  series: [['Blue', 'cone-l', 1, 2, 1], ['Yellow', 'cone-r', 3, 4, 1], ['Blue', 'cone-l', 5, 2], ['Yellow', 'cone-r', 6, 4]].map(([name, c, i, n, old]) => ({ color: c, dash: old, dots: !old, points: data.votes[key].map(r => ({ x: r[0], y: r[i], tip: `${fmt(r[i])}% of ${r[n]} ${name.toLowerCase()} sightings\n${r[0] - .5} to ${r[0] + .5} m, ${old ? 'one region per cone' : 'joined regions'}` })) })),
  table: { head: ['Range (m)', 'Blue sightings', 'One region (%)', 'Joined (%)', 'Yellow sightings', 'One region (%)', 'Joined (%)'], rows: data.votes[key].map(r => [`${r[0] - .5} to ${r[0] + .5}`, r[2], r[1], r[5], r[4], r[3], r[6]]) } });
};
chart('votes-noon', voteChart('noon', 'Noon'));
chart('votes-sun', voteChart('low_sun_ahead', 'Low sun ahead'));
