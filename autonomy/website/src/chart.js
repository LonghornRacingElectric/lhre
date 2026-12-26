/* chart.js: the chart forms of the site. A page registers its charts in charts.js:
     chart('name', (el, data) => xy(el, {...}));      for <div data-chart="name"></div>
   Colours are letters: a blue, b orange, c purple, d green, m grey. AUTHORING.md has examples. */
const CHARTS = {};
const chart = (name, draw) => { CHARTS[name] = draw; };
const drawCharts = d => $$('[data-chart]').forEach(el => { el.classList.add('chart'); CHARTS[el.dataset.chart]?.(el, d); });
const ink = c => `var(--${c === 'm' ? 'ink-2' : c})`; // SVG resolves it where the mark is, so a chart on a dark plate gets the dark colours

const lin = (a, b, c, d) => v => c + (v - a) / (b - a) * (d - c);
const log = (a, b, c, d) => v => c + Math.log(v / a) / Math.log(b / a) * (d - c);
function nice(lo, hi, n = 5) {
  const raw = (hi - lo) / n, p = 10 ** Math.floor(Math.log10(raw)), k = raw / p;
  const step = (k < 1.5 ? 1 : k < 3.5 ? 2 : k < 7.5 ? 5 : 10) * p, out = [];
  for (let t = Math.ceil(lo / step - 1e-9) * step; t <= hi + step * 1e-9; t += step) out.push(+t.toFixed(10));
  return out;
}

/* An SVG that redraws at the width of its box. draw(svg, width, height) */
function plot(host, height, draw) {
  const box = h('div');
  host.append(box);
  let last = 0;
  const go = force => {
    const w = Math.floor(box.clientWidth);
    if (!w || (!force && w === last)) return;
    last = w;
    const H = typeof height === 'function' ? height(w) : height;
    const v = s('svg', { width: w, height: H, viewBox: `0 0 ${w} ${H}`, role: 'img', 'aria-label': host.dataset.alt || '' });
    draw(v, w, H);
    box.replaceChildren(v);
  };
  redraws.push(() => go(true));
  new ResizeObserver(() => go(false)).observe(box);
  go(true);
}
const path = (pts, stroke, w = 2, dash) => s('path', { d: 'M' + pts.map(p => p.map(n => n.toFixed(1)).join(' ')).join('L'), fill: 'none', stroke, 'stroke-width': w, 'stroke-linejoin': 'round', 'stroke-linecap': 'round', 'stroke-dasharray': dash });

/* Lines, points, bands and error bars on one pair of axes.
   xy(el, {
     title, height,
     x: {label, min, max, ticks, fmt, log}, y: {...},          // label holds the unit
     series: [{name, color: 'a', points: [[x, y], ...] or [{x, y, lo, hi, tip}, ...],
               line: true, dots: true, dash: true, width: 2, r: 4, band: true, label: 'at the end of the line'}],
     refs: [{y: 3, text: 'limit'}, {x: 2, text: 'fault'}],
     notes: [{x, y, text, dx, dy, anchor}],
     table: {head: [...], rows: [[...]]}                       // else it is made from the series
   }) */
function xy(el, o) {
  if (o.title) el.append(h('p', { class: 'ct' }, o.title));
  const series = o.series.map(q => ({ color: 'a', line: true, dots: q.points.length < 40, ...q, points: q.points.map(p => Array.isArray(p) ? { x: p[0], y: p[1] } : p).filter(p => p.x != null && p.y != null) }));
  const named = series.filter(q => q.name);
  if (named.length > 1) el.append(legend(named.map(q => [q.color, q.name, q.line ? 'ln' : 'pt'])));
  const all = series.flatMap(q => q.points), ys = all.flatMap(p => [p.y, p.lo ?? p.y, p.hi ?? p.y]).concat((o.refs || []).filter(r => r.y != null).map(r => r.y));
  const X = { min: Math.min(...all.map(p => p.x)), max: Math.max(...all.map(p => p.x)), ...o.x };
  const Y = { min: Math.min(o.y?.log ? Infinity : 0, ...ys), max: Math.max(...ys) * 1.06, ...o.y };
  const digits = t => { const m = Math.max(...t.map(v => (String(v).split('.')[1] || '').length)); return v => fmt(v, m); };
  const decades = a => { const r = []; for (let p = Math.ceil(Math.log10(a.min) - 1e-9); p <= Math.log10(a.max) + 1e-9; p++) r.push(10 ** p); return r; };
  plot(el, o.height || (w => w < 520 ? 280 : 340), (v, w, H) => {
    const yt = Y.ticks || (Y.log ? decades(Y) : nice(Y.min, Y.max, 5)), yf = Y.fmt || (Y.log ? String : digits(yt));
    const xt = X.ticks || (X.log ? decades(X) : nice(X.min, X.max, w < 420 ? 4 : 7)), xf = X.fmt || (X.log ? String : digits(xt));
    const L = Math.max(34, 12 + 7.6 * Math.max(...yt.map(t => yf(t).length))), R = w - (o.right ?? 14), T = Y.label ? 32 : 12, B = H - (X.label ? 48 : 26);
    const x = (X.log ? log : lin)(X.min, X.max, L, R), y = (Y.log ? log : lin)(Y.min, Y.max, B, T), near = [];
    for (const t of yt) v.append(s('line', { x1: L, x2: R, y1: y(t), y2: y(t), stroke: css('--rule') }), s('text', { x: L - 8, y: y(t) + 5, 'text-anchor': 'end' }, yf(t)));
    for (const t of xt) v.append(s('line', { x1: x(t), x2: x(t), y1: B, y2: B + 5, stroke: css('--rule') }), s('text', { x: x(t), y: B + 20, 'text-anchor': 'middle' }, xf(t)));
    if (Y.label) v.append(s('text', { x: 0, y: 14 }, Y.label));
    if (X.label) v.append(s('text', { x: R, y: B + 42, 'text-anchor': 'end' }, X.label));
    const id = 'c' + Math.random().toString(36).slice(2), g = s('g', { 'clip-path': `url(#${id})` });
    v.append(s('clipPath', { id }), g);
    v.lastChild.previousSibling.append(s('rect', { x: L - 6, y: T - 6, width: R - L + 12, height: B - T + 12 }));
    for (const r of o.refs || []) {
      const vert = r.x != null, p = vert ? x(r.x) : y(r.y);
      v.append(s('line', vert ? { x1: p, x2: p, y1: T, y2: B, stroke: css('--ink-2'), 'stroke-dasharray': '5 4' } : { x1: L, x2: R, y1: p, y2: p, stroke: css('--ink-2'), 'stroke-dasharray': '5 4' }));
      if (r.text) v.append(s('text', vert ? { x: p + (r.left ? -7 : 7), y: T + 12, 'text-anchor': r.left ? 'end' : 'start' } : { x: R, y: p + (r.below ? 16 : -7), 'text-anchor': 'end' }, r.text));
    }
    for (const q of series) {
      const col = ink(q.color), P = q.points.map(p => [x(p.x), y(p.y)]);
      if (q.band) g.append(s('path', { d: 'M' + q.points.map(p => `${x(p.x)} ${y(p.hi)}`).join('L') + 'L' + [...q.points].reverse().map(p => `${x(p.x)} ${y(p.lo)}`).join('L') + 'Z', fill: col, opacity: .18 }));
      else for (const p of q.points) if (p.lo != null && p.hi != null && p.lo !== p.hi) g.append(s('line', { x1: x(p.x), x2: x(p.x), y1: y(p.lo), y2: y(p.hi), stroke: col, 'stroke-width': 7, opacity: .3, 'stroke-linecap': 'round' }));
      if (q.line && P.length > 1) g.append(path(P, col, q.width || 2, q.dash ? '7 5' : null));
      if (q.dots) P.forEach(p => g.append(s('circle', { cx: p[0], cy: p[1], r: q.r || 4.5, fill: col, stroke: css('--paper'), 'stroke-width': q.r && q.r < 3 ? 0 : 1.5 })));
      if (q.label && P.length) v.append(s('text', { x: P.at(-1)[0] + 8, y: P.at(-1)[1] + 5, class: 's' }, q.label));
      q.points.forEach((p, i) => near.push([...P[i], p.tip || `${named.length > 1 ? q.name + '\n' : ''}${xf(p.x)}, ${Y.tipFmt ? Y.tipFmt(p.y) : fmt(p.y, Math.abs(p.y) < 10 ? 2 : 1)}`, col]));
    }
    for (const n of o.notes || []) v.append(s('text', { x: x(n.x) + (n.dx || 0), y: y(n.y) + (n.dy || 0), 'text-anchor': n.anchor || 'start', class: 's' }, n.text));
    const ring = s('circle', { r: 8, fill: 'none', 'stroke-width': 2, visibility: 'hidden' }), pad = s('rect', { x: L, y: T, width: R - L, height: B - T, class: 'hit', 'data-near': '' });
    pad.addEventListener('pointermove', e => {
      const b = v.getBoundingClientRect(), mx = e.clientX - b.left, my = e.clientY - b.top;
      let best, d = 1600;
      for (const n of near) { const k = (n[0] - mx) ** 2 + (n[1] - my) ** 2; if (k < d) { d = k; best = n; } }
      if (!best) { ring.setAttribute('visibility', 'hidden'); return hideTip(); }
      ring.setAttribute('cx', best[0]); ring.setAttribute('cy', best[1]); ring.setAttribute('stroke', best[3]); ring.setAttribute('visibility', 'visible');
      showTip(pad, b.left + best[0], b.top + best[1], best[2]);
    });
    pad.addEventListener('pointerleave', () => { ring.setAttribute('visibility', 'hidden'); hideTip(); });
    v.append(ring, pad);
  });
  const t = o.table === undefined && all.length <= 80 ? {
    head: [...(named.length > 1 ? ['Series'] : []), X.label || 'x', Y.label || 'y'],
    rows: series.flatMap(q => q.points.map(p => [...(named.length > 1 ? [q.name || ''] : []), p.x, p.y])) } : o.table;
  if (t) dataTable(el, t.head, t.rows, t.label);
}

/* Horizontal bars. hbars(el, {title, max, ref: {v, text}, legend: [['a', 'C++'], ['m', 'Python']],
     rows: [{label, note, bars: [{v: 1.2, c: 'a', t: '1.2 ms', tip} or {parts: [{v, c}], t, tip}]}], table}) */
function hbars(el, o) {
  if (o.title) el.append(h('p', { class: 'ct' }, o.title));
  if (o.legend) el.append(legend(o.legend));
  const size = b => b.parts ? b.parts.reduce((n, p) => n + p.v, 0) : b.v;
  const max = o.max || Math.max(o.ref?.v || 0, ...o.rows.flatMap(r => r.bars.map(size))) * 1.02;
  el.append(h('ul', { class: 'bars' }, o.rows.map(r => h('li', {},
    h('div', { class: 'lab' }, h('span', {}, r.label), r.note ? h('span', {}, r.note) : null),
    r.bars.map(b => {
      const trk = h('div', { class: b.parts ? 'trk st' : 'trk' }, (b.parts || [b]).map(p => {
        const e = h('span', { class: 'f-' + (p.c || 'a') });
        e.style.width = `calc(${100 * p.v / max}% - ${b.parts ? 2 : 0}px)`;
        return e;
      }));
      if (o.ref) { const l = h('i', { class: 'ref' }); l.style.left = 100 * o.ref.v / max + '%'; trk.append(l); }
      return h('div', { class: 'bar', tabindex: 0, 'data-tip': b.tip || `${b.t}\n${r.label}` }, trk, h('span', { class: 'val' }, b.t));
    })))));
  if (o.ref?.text) el.append(h('p', { class: 'ck' }, 'Dashed line: ' + o.ref.text));
  if (o.table) dataTable(el, o.table.head, o.table.rows, o.table.label);
}

/* Histogram. hist(el, {title, x: {label}, y: {label}, series: [{name, color, values}], bins: 30, min, max, refs}) */
function hist(el, o) {
  const all = o.series.flatMap(q => q.values), lo = o.min ?? Math.min(...all), hi = o.max ?? Math.max(...all), n = o.bins || 30, k = (hi - lo) / n;
  if (o.title) el.append(h('p', { class: 'ct' }, o.title));
  if (o.series.length > 1) el.append(legend(o.series.map(q => [q.color || 'a', q.name])));
  const count = o.series.map(q => { const c = Array(n).fill(0); for (const x of q.values) if (x >= lo && x <= hi) c[Math.min(n - 1, Math.floor((x - lo) / k))]++; return c; });
  const top = Math.max(...count.flat());
  plot(el, o.height || 280, (v, w, H) => {
    const yt = nice(0, top, 4), L = 12 + 8 * String(yt.at(-1)).length + 8, R = w - 12, T = 32, B = H - 48, x = lin(lo, hi, L, R), y = lin(0, top * 1.05, B, T);
    for (const t of yt) v.append(s('line', { x1: L, x2: R, y1: y(t), y2: y(t), stroke: css('--rule') }), s('text', { x: L - 8, y: y(t) + 5, 'text-anchor': 'end' }, fmt(t)));
    for (const t of nice(lo, hi, w < 420 ? 4 : 7)) v.append(s('text', { x: x(t), y: B + 20, 'text-anchor': 'middle' }, String(t)));
    v.append(s('text', { x: 0, y: 14 }, o.y?.label || 'Count'), s('text', { x: R, y: B + 42, 'text-anchor': 'end' }, o.x?.label || ''));
    const bw = (x(lo + k) - x(lo)) / o.series.length;
    count.forEach((c, j) => c.forEach((m, i) => m && v.append(s('rect', { x: x(lo + i * k) + j * bw + .5, width: Math.max(1, bw - 1), y: y(m), height: B - y(m), fill: ink(o.series[j].color || 'a'), 'data-tip': `${fmt(m)}\n${+(lo + i * k).toPrecision(4)} to ${+(lo + (i + 1) * k).toPrecision(4)}` }))));
    for (const r of o.refs || []) v.append(s('line', { x1: x(r.x), x2: x(r.x), y1: T, y2: B, stroke: css('--ink-2'), 'stroke-dasharray': '5 4' }), s('text', { x: x(r.x) + 7, y: T + 12 }, r.text));
  });
}

/* Every value as a dot, one row for each group. strip(el, {title, x: {label, min, max}, rows: [{label, color, values: [n | {v, tip}]}], refs}) */
function strip(el, o) {
  if (o.title) el.append(h('p', { class: 'ct' }, o.title));
  const val = q => typeof q === 'number' ? q : q.v, all = o.rows.flatMap(r => r.values.map(val));
  const lo = o.x?.min ?? Math.min(...all), hi = o.x?.max ?? Math.max(...all), rh = 46;
  plot(el, o.rows.length * rh + 50, (v, w, H) => {
    const L = 8, R = w - 12, B = H - 48, x = lin(lo, hi, L, R);
    for (const t of nice(lo, hi, w < 420 ? 4 : 7)) v.append(s('line', { x1: x(t), x2: x(t), y1: 0, y2: B, stroke: css('--rule') }), s('text', { x: x(t), y: B + 20, 'text-anchor': 'middle' }, String(t)));
    v.append(s('text', { x: R, y: B + 42, 'text-anchor': 'end' }, o.x?.label || ''));
    for (const r of o.refs || []) v.append(s('line', { x1: x(r.x), x2: x(r.x), y1: 0, y2: B, stroke: css('--ink-2'), 'stroke-dasharray': '5 4' }), s('text', { x: x(r.x) + 7, y: 14 }, r.text));
    o.rows.forEach((r, i) => {
      const y = i * rh + 31;
      v.append(s('text', { x: L, y: y - 14, class: 's' }, r.label));
      r.values.forEach(q => v.append(s('circle', { cx: x(val(q)), cy: y, r: 5, fill: ink(r.color || 'a'), opacity: .6, 'data-tip': q.tip || `${fmt(val(q), 2)}\n${r.label}` })));
    });
  });
}
