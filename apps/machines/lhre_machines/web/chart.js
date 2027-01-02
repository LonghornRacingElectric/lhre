// The charts on a time axis: bars over the load of a machine, and small charts of one value below it.
// A move of the axis draws them again for each picture. So what costs time is made once, for all that is
// loaded: the bars, their rows, and the areas of the load. A picture only puts them in their place.

import { h } from './dom.js';
import { CI, SIZE, layoutBars, tones } from './bars.js';
import { OWNERS, active, clock, endText, hasFailure, markText, ownerAt, plural, range, ticks } from './logic.js';
import { STATES, shape } from './parts.js';

const spoken = (bar, now) => {
  const { job, mark } = bar;
  if (mark) { const { word, since, end } = markText(mark, now); return [word, bar.person, bar.title, ...(mark.ended_at != null && mark.from_at != null ? [range(mark.from_at, mark.ended_at, now)] : [since, end])].filter(Boolean).join(', '); }
  return (job ? [job.id, job.title, STATES[job.state], job.person, `${active(job) ? 'ends' : 'ended'} ${endText(job, now).text}`,
    job.needs.exclusive && 'exclusive', hasFailure(job) && job.units?.failed && `${plural(job.units.failed, 'run')} failed`] : [...bar.words, bar.fact]).filter(Boolean).join(', ');
};

/** The bars with their words for the tooltip and for a screen reader, which cost too much for each picture. */
export const withWords = (bars, now) => bars.map(bar => ({ ...bar, said: spoken(bar, now) }));

/** These have no outline. */
const FILLED = ['done', 'run', 'late', 'alone', 'next-late', 'wait-late', 'open'];
/** [icon] [person] [title] ... [time]. Where the label crosses from one fill to the next, its color changes. */
function barLabel({ label, pieces }, y, tall, ctx) {
  const k = ctx.scale, { icon: name, pill: person, title, fact, side, x } = label, ci = person === CI;
  const pillAt = x + (SIZE.icon + SIZE.between) * k, titleAt = pillAt + (person ? label.pillWidth + SIZE.between * k : 0), base = y + 14.5 * k;
  const letters = [
    h('g', { transform: `translate(${x} ${y + 4 * k}) scale(${k})` }, shape(name)),
    title && h('text', { class: 't', x: titleAt, y: base }, title),
    fact && (label.factAt ? h('text', { class: 't fact', x: label.factAt, y: base, 'text-anchor': 'end' }, fact) : h('text', { class: 't fact', x: x + label.width, y: base, 'text-anchor': 'end' }, fact)),
  ];
  const end = label.factAt ?? x + label.width, under = side === 'in' ? tones(pieces).filter(t => t.from < end && t.to > x) : [];
  return [
    // Beside its bar, the letters stand on the page, and not on the line of the present time.
    side !== 'in' && h('rect', { class: 'paper', x: x - 2, width: label.width + 4, y: y + 1, height: tall - 2 }),
    under.length < 2 ? h('g', { class: under[0]?.tone || 'on-pale' }, letters)
      : under.map(({ tone, from, to }) => h('svg', { class: tone, x: from, y, width: to - from, height: tall }, h('g', { transform: `translate(${-from} ${-y})` }, letters))),
    person && h('g', { class: ci ? 'who-pill ci' : 'who-pill' }, h('rect', { x: pillAt, y: y + 3 * k, width: label.pillWidth, height: tall - 6 * k, rx: ci ? 2 * k : (tall - 6 * k) / 2 }),
      h('text', { x: pillAt + label.pillWidth / 2, y: base - 0.6 * k, 'text-anchor': 'middle' }, person)),
  ];
}

/** The outline of a piece. Between two pieces there is no line, because it would cut the letters. The fill changes there. */
function outline({ x, w }, y, tall, before, after) {
  const a = x + (before ? 0 : 0.5), b = x + w - (after ? 0 : 0.5), top = y + 0.5, low = y + tall - 0.5;
  return `M${a} ${low}${before ? 'M' : 'V'}${before ? `${a} ${top}` : top}H${b}${after ? 'M' : 'V'}${after ? `${b} ${low}` : low}H${a}`;
}

function drawBar(bar, top, ctx) {
  const k = ctx.scale, { pieces, cap } = bar, y = top + bar.row * 24 * k, tall = 20 * k, words = bar.said;
  const firm = pieces.filter(p => !p.look.endsWith('-late') && p.look !== 'open' && p.look !== 'stub'), past = firm.filter(p => p.look !== 'next' && p.look !== 'wait');
  return h(bar.href ? 'a' : 'g', { key: bar.key, href: bar.href, class: `job ${bar.kind}`, 'aria-label': words, role: bar.href ? null : 'img', 'data-tip': words },
    pieces.map((p, i) => [h('rect', { class: `b-${p.look}`, x: p.x, width: p.w, y, height: tall }), !FILLED.includes(p.look) && h('path', { class: `o-${p.look}`, d: outline(p, y, tall, i > 0, i < pieces.length - 1) })]),
    bar.edge && past.length > 0 && h('rect', { class: `f-${bar.edge}`, x: past[0].x, width: past.at(-1).x + past.at(-1).w - past[0].x, y: y + tall - 3 * k, height: 3 * k }),
    bar.alone && firm.length > 0 && h('rect', { class: 'frame', x: firm[0].x + 1, width: Math.max(1, firm.at(-1).x + firm.at(-1).w - firm[0].x - 2), y: y + 1, height: tall - 2 }),
    cap && h('path', { class: `cap ${cap.kind}`, d: `M${cap.x} ${y - 1}v${tall + 2}` }),
    bar.label && barLabel(bar, y, tall, ctx));
}

// All machines have the same axis, so the last answer is often the next one.
let last = { key: null, ticks: [] };
function ticksOf(from, to, width, gap) {
  const key = `${from} ${to} ${width} ${gap}`;
  if (last.key !== key) last = { key, ticks: ticks(from, to, width, gap) };
  return last.ticks;
}

const HALF = 34; // of the tag with the present time, in pixels
const nowTag = (at, now, k) => {
  const half = HALF * k;
  return h('g', { class: 'nowtag' }, h('rect', { x: at - half, y: 0, width: 2 * half, height: 17 * k, rx: 2 }),
    h('text', { x: at, y: 12.5 * k, 'text-anchor': 'middle' }, clock(now)));
};

/** The days and hours over a chart, with the present time. */
export function axisLabels({ from, to, now }, width, ctx) {
  const k = ctx.scale, x = t => (t - from) / (to - from) * width, live = now >= from && now <= to;
  // The tag never leaves the chart, and no other time stands below it.
  const tag = Math.min(Math.max(x(now), HALF * k), width - HALF * k), half = t => t.text.length * 3.7 * k, place = t => Math.min(Math.max(x(t.t), half(t)), width - half(t));
  return [
    ticksOf(from, to, width, 72 * k).filter(t => !live || Math.abs(place(t) - tag) > HALF * k + half(t)).map(t => {
      const at = x(t.t), side = at < half(t) ? 'start' : at > width - half(t) ? 'end' : 'middle';
      return h('text', { class: t.day ? 'day' : null, x: side === 'start' ? 0 : side === 'end' ? width : at, y: 12.5 * k, 'text-anchor': side }, t.text);
    }),
    live && nowTag(tag, now, k),
  ];
}

/* ---- what is made once ---- */

/** The areas of each owner as one path each, in seconds after `base` and in threads. CI has a pattern, which must not stretch. */
function areas(points, threads, base) {
  const paths = Object.fromEntries(OWNERS.map(o => [o, '']));
  for (const p of points) {
    let low = 0;
    for (const o of OWNERS) {
      const high = Math.min(threads, low + (p.owners?.[o] ?? 0));
      if (high > low && o !== 'ci') paths[o] += `M${p.from - base} ${low}V${high}H${p.to - base}V${low}Z`;
      low = high;
    }
  }
  return paths;
}

/** Times that touch, as one. */
const joined = spans => spans.reduce((out, s) => { const last = out.at(-1); if (last && s.from - last.to < 1) last.to = s.to; else out.push({ from: s.from, to: s.to }); return out; }, []);

/** The load of a machine, ready to draw. `blanks` are the times of which nothing came yet. */
export function loadOf({ points, blanks }, threads) {
  const base = points[0]?.from ?? 0;
  return { points, blanks, threads, base, paths: areas(points, threads, base), gaps: joined(points.filter(p => !p.owners)), ci: points.filter(p => p.owners?.ci > 0) };
}

/** One value over the time as a line with a ground, in seconds after `base` and in parts of `max`. */
export function seriesOf(points, valueOf, max) {
  const base = points[0]?.from ?? 0;
  let line = '', under = '', pen = 'M';
  for (const p of points) {
    const value = valueOf(p), v = value == null ? null : Math.round(Math.min(1, value / max) * 1e4) / 1e4;
    if (v != null) {
      line += `${pen}${(p.from + p.to) / 2 - base} ${v}`;
      under += `M${p.from - base} 0V${v}H${p.to - base}V0Z`;
    }
    pen = v == null ? 'M' : 'L';
  }
  return { base, line, under };
}

/* ---- one picture ---- */

const box = (x, from, to, top, low, width) => { const a = Math.max(-4, x(from)), b = Math.min(width + 4, x(to)); return b > a ? `M${a} ${top}H${b}V${low}H${a}Z` : ''; };
/** Puts a path of seconds and values in its place. */
const placed = ({ from, to }, base, width, floor, tall) => `translate(${(base - from) / (to - from) * width} ${floor}) scale(${width / (to - from)} ${-tall})`;

const grid = ({ from, to }, width, top, low, k) => {
  const at = ticksOf(from, to, width, 72 * k), lines = days => at.filter(t => Boolean(t.day) === days).map(t => `M${Math.round((t.t - from) / (to - from) * width) + 0.5} ${top}V${low}`).join('');
  return [h('path', { class: 'grid', d: lines(false) }), h('path', { class: 'grid midnight', d: lines(true) })];
};

function drawLoad({ points, blanks, threads, base, paths, gaps, ci }, view, { now, yields }, { roof, floor, x, width }) {
  const y = v => floor - v / threads * (floor - roof), seen = s => s.to > view.from && s.from < view.to, put = placed(view, base, width, floor, (floor - roof) / threads);
  return [
    h('path', { class: 'blank', d: blanks.filter(seen).map(s => box(x, s.from, s.to, roof, floor, width)).join('') }),
    h('path', { class: 'u-none', d: gaps.filter(seen).map(s => box(x, s.from, Math.min(s.to, now), roof, floor, width)).join('') }),
    OWNERS.map(o => paths[o] && h('path', { key: o, class: `a-${ownerAt(o, yields)}`, d: paths[o], transform: put })),
    h('path', { class: 'a-ci', d: ci.filter(seen).map(p => { const low = (p.owners.system ?? 0) + (p.owners.filed ?? 0); return box(x, p.from, p.to, y(Math.min(threads, low + p.owners.ci)), y(Math.min(threads, low)), width); }).join('') }),
    h('path', { class: 'limit', d: `M0 ${Math.round(roof) + 0.5}H${width}` }), h('path', { class: 'base', d: `M0 ${Math.round(floor) + 0.5}H${width}` }),
  ];
}

/**
 * All that a machine did, over its load, on one time axis. `view` has the time that one sees, and it changes while
 * the axis moves. `load` is null for a machine that nobody measures, and then the load has no place. `unit` says
 * how many threads the top of the load is. `empty` stands in a chart without bars.
 */
export function machineChart(opt, width, ctx) {
  const { view, now, load, axis, unit, loadHeight, maxRows, empty } = opt, { from, to } = view, k = ctx.scale;
  const x = t => (t - from) / (to - from) * width, live = now >= from && now <= to;
  const { bars, rows, hidden } = layoutBars(opt.bars, { from, to, now, width, measure: ctx.measure, scale: k, maxRows, memory: opt.memory, moving: view.moving });
  const top = (axis ? 24 : 12) * k, barsEnd = top + Math.max(1, rows) * 24 * k + (hidden ? 18 * k : 0);
  const roof = barsEnd + (unit ? 18 : 4) * k, floor = load ? roof + loadHeight * k : barsEnd, height = Math.ceil(floor + (load ? 12 : 8) * k);
  return h('svg', { width, height, viewBox: `0 0 ${width} ${height}`, role: 'group', 'aria-label': opt.label },
    grid(view, width, (axis ? 20 : 2) * k, floor, k), load && width > 0 && drawLoad(load, view, opt, { roof, floor, x, width }),
    live && h('path', { class: 'now', d: `M${x(now)} ${(axis ? 16 : 2) * k}V${floor + 4 * k}` }),
    load && unit && h('text', { class: 'unit', x: width, y: roof - 5 * k, 'text-anchor': 'end' }, `${load.threads} threads`),
    bars.map(b => drawBar(b, top, ctx)),
    !bars.length && empty && h('text', { class: 'hint', x: 6 * k, y: top + 14.5 * k }, empty),
    hidden > 0 && h('a', { href: opt.more, class: 'more' }, h('text', { class: 't', ...(live && x(now) < width - 90 * k ? { x: x(now) + 7 * k } : { x: width, 'text-anchor': 'end' }), y: barsEnd - 4 * k }, plural(hidden, 'more job'))),
    axis && axisLabels({ from, to, now }, width, ctx));
}

/** A small chart of one value, on the axis of the chart above it. `series` comes from `seriesOf`. */
export function lineChart({ view, now, series }, width, ctx) {
  const { from, to } = view, k = ctx.scale, height = 46 * k, x = t => (t - from) / (to - from) * width, put = placed(view, series.base, width, height - 1, height - 4);
  return h('svg', { width, height, viewBox: `0 0 ${width} ${height}`, 'aria-hidden': 'true' },
    grid(view, width, 0, height, k),
    width > 0 && [h('path', { class: 'under', d: series.under, transform: put }), h('path', { class: 'limit', d: `M0 3.5H${width}` }), h('path', { class: 'curve', d: series.line, transform: put })],
    h('path', { class: 'base', d: `M0 ${height - 0.5}H${width}` }),
    now >= from && now <= to && h('path', { class: 'now', d: `M${x(now)} 0V${height}` }));
}
