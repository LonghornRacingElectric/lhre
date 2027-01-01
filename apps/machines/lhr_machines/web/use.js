// "Use": do we waste our computers? How much of the time each machine works, and how many of its threads.
// Time and load are two questions, so they never share a bar or a color. Time is ink on a pale ground.
// Load has the colors of its owners, as on each other page.

import { h } from './dom.js';
import { DAY, HOUR, date, duration, fromLocal, midnight, ownerAt, plural, weekday, when } from './logic.js';
import { machinePath } from './parts.js';

const WEEK = 7 * DAY, MONDAY = 4 * DAY; // January 5, 1970 was a Monday
const USES = { '7d': ['7 days', 7, 'In the last 7 days'], '30d': ['30 days', 30, 'In the last 30 days'], '1y': ['1 year', 365, 'In the last year'] };
export const readUse = search => { const range = new URLSearchParams(search).get('range'); return Object.hasOwn(USES, range) ? range : '7d'; };
/** The midnight at which a range starts. Today is its last day. */
export const useFrom = (range, now) => fromLocal(midnight(now) - (USES[range][1] - 1) * DAY);

/* ---- shares ---- */

/**
 * The time of a machine as shares of the time that we measured, or null without any. `unseen` is time
 * in which the machine was online and nobody measured its load. It is not idle.
 */
export function timeParts({ online, in_use }) {
  if (online == null) return null;
  const known = in_use != null || online === 0;
  return { use: known ? online * in_use : 0, idle: known ? online * (1 - in_use) : 0, off: 1 - online, unseen: known ? 0 : online };
}

/** Whole percents that add up to `total`. A small part says "under 1%", because it is not nothing. */
export function percents(shares, total = 1) {
  const exact = shares.map(s => s < 1e-4 ? 0 : s * 100), whole = exact.map(Math.floor);
  const order = exact.map((s, i) => [s - whole[i], i]).sort((a, b) => b[0] - a[0]), left = Math.round(total * 100) - whole.reduce((a, b) => a + b, 0);
  for (const [, i] of order.slice(0, Math.max(0, left))) whole[i]++;
  return exact.map((s, i) => s > 0 && (whole[i] === 0 || s < 0.5) ? 'under 1%' : whole[i] === 100 && s < 99.99 ? 'over 99%' : `${whole[i]}%`);
}
/** One share alone. */
const percentOf = share => percents([share, 1 - share])[0];

/** The words for each part of the time, without the parts that are zero. */
function timeWords(parts) {
  const all = [['in use', parts.use], ['idle', parts.idle], ['online, use not measured', parts.unseen], ['offline', parts.off]], text = percents(all.map(([, share]) => share));
  return all.map(([word, share], i) => ({ word, share, text: text[i] })).filter(({ word, share }) => share >= 0.001 || (word === 'in use' && parts.idle > 0));
}

/** The load of each owner that has some, in the words of the machine. */
function loadWords({ load, by_owner }, yields) {
  const known = ['filed', 'ci', 'unfiled', 'system'].filter(o => by_owner?.[o] > 0), text = percents(known.map(o => by_owner[o]), load);
  return known.map((o, i) => ({ owner: ownerAt(o, yields), share: by_owner[o], text: text[i] }));
}
const LOAD = { filed: 'filed jobs', ci: 'CI', unfiled: 'unfiled', people: 'people', system: 'system' };

/* ---- the days ---- */

/**
 * One column for each day (or week) from `from` to `to`, with the seconds of each part. `lost` is
 * time that nobody measured. `cells` are the hours of a day at their places, if the answer has hours.
 */
export function columns(u, { from, to }, step) {
  const days = new Map(u.days.filter(Boolean).map(d => [midnight(d.at), d])), out = [];
  for (let key = midnight(from); fromLocal(key) < to; key += DAY) {
    const start = fromLocal(key), end = fromLocal(key + DAY), entry = days.get(key), parts = entry && timeParts(entry);
    const a = Math.max(start, from), b = Math.min(end, to), seen = parts ? Math.max(0, b - Math.max(a, u.tracked_since ?? a)) : 0;
    const group = step === DAY ? key : Math.floor((key - MONDAY) / WEEK) * WEEK + MONDAY;
    let col = out.at(-1);
    if (col?.key !== group) out.push(col = { key: group, from: fromLocal(group), to: fromLocal(group + step), lost: 0, use: 0, idle: 0, off: 0, unseen: 0, busy: 0, up: 0, cells: null });
    col.lost += b - a - seen;
    for (const part of ['use', 'idle', 'off', 'unseen']) col[part] += seen * (parts?.[part] ?? 0);
    if (entry?.load != null) { col.up += seen * entry.online; col.busy += seen * entry.online * entry.load; }
  }
  if (step === DAY && u.hours) {
    for (const col of out) col.cells = [];
    for (const hour of u.hours) {
      const col = out.find(c => c.from <= hour.at && hour.at < c.to), parts = timeParts(hour), place = t => (t - col.from) / (col.to - col.from);
      if (col && parts) col.cells.push({ from: place(hour.at), to: Math.min(1, place(Math.min(hour.at + HOUR, to))), parts });
    }
  }
  return out;
}

const title = (col, step, now) => step === DAY ? `${weekday(col.from)}, ${date(col.from, now)}` : `Week of ${date(col.from, now)}`;

/** The days over the columns. A label that has no room is left out. */
function dayLabels(cols, step, width, ctx) {
  const k = ctx.scale, slot = width / cols.length, all = cols.map((c, i) => {
    const day = date(c.from, ctx.now), month = day.slice(0, 3);
    if (step === WEEK) return { i, text: i === 0 || month !== date(cols[i - 1].from, ctx.now).slice(0, 3) ? month : null, end: 'start' };
    if (cols.length > 7) return { i, text: weekday(c.from) === 'Mon' ? day : null, end: 'start' };
    return { i, text: slot > 46 * k ? `${weekday(c.from)} ${day.split(' ')[1].replace(',', '')}` : weekday(c.from), end: 'middle' };
  });
  let free = 0;
  return all.filter(l => l.text).map(({ i, text, end }) => {
    const long = text.length * 7.1 * k, x = end === 'middle' ? (i + 0.5) * slot : i * slot, left = end === 'middle' ? x - long / 2 : x;
    if (left < free - 1 || left + long > width + 2) return null;
    free = left + long + 6 * k;
    return h('text', { x, y: 12.5 * k, 'text-anchor': end }, text);
  });
}

const r = n => Math.round(n * 100) / 100;
const box = (x, top, wide, bottom) => bottom - top < 0.05 ? '' : `M${r(x)} ${r(top)}V${r(bottom)}H${r(x + wide)}V${r(top)}Z`;
const SHADES = 4;

/** A week as a calendar, or a longer time as stacks: each column is one day (or week), and all its height is the time in it. */
function dayChart(cols, step, { axis }, width, ctx) {
  const k = ctx.scale, tall = 48 * k, top = axis ? 20 * k : 0, slot = width / cols.length, gap = slot > 12 ? 3 : slot > 4 ? 2 : 0.5, wide = Math.max(1, Math.min(slot - gap, 44 * k));
  const paths = { frame: '', idle: '', none: '', use: Array(SHADES + 1).fill('') };
  cols.forEach((c, i) => {
    const x = i * slot + (slot - wide) / 2, length = c.to - c.from, y = part => top + part * tall;
    // The time that is not over yet, and the time before the range, have no frame.
    const inside = (c.lost + c.use + c.idle + c.off + c.unseen) / length;
    if (c.cells) {
      paths.frame += box(x, y(0), wide, y(inside));
      const runs = [];
      for (const { from, to, parts } of c.cells) {
        const look = parts.unseen > 0.5 ? 'none' : parts.off > 0.5 ? 'off' : parts.use > 0 ? Math.ceil(parts.use / (parts.use + parts.idle) * SHADES - 1e-6) : 'idle', last = runs.at(-1);
        if (last && last.look === look && Math.abs(last.to - from) < 1e-3) last.to = to; else runs.push({ look, from, to });
      }
      let end = 0;
      for (const { look, from, to } of [...runs, { look: 'off', from: inside, to: inside }]) {
        if (from - end > 1e-3) paths.none += box(x, y(end), wide, y(from));
        end = to;
        if (look === 'none' || look === 'idle') paths[look] += box(x, y(from), wide, y(to));
        else if (look !== 'off') paths.use[look] += box(x, y(from), wide, y(to));
      }
      return;
    }
    let base = 1;
    paths.frame += box(x, y(1 - inside), wide, y(1));
    const put = seconds => { const from = base; base -= seconds / length; return box(x, y(base), wide, y(from)); };
    paths.use[SHADES] += put(c.use);
    paths.idle += put(c.idle);
    put(c.off);
    paths.none += put(c.unseen + c.lost);
  });
  const weekend = step === DAY ? cols.map((c, i) => ['Sat', 'Sun'].includes(weekday(c.from)) ? box(i * slot, top + tall + 3 * k, slot, top + tall + 5 * k) : '').join('') : '', height = top + tall + 5 * k;
  return h('svg', { width, height, viewBox: `0 0 ${width} ${height}`, 'aria-hidden': 'true', 'data-columns': cols.length },
    weekend && h('path', { class: 'u-weekend', d: weekend }),
    paths.frame && h('path', { class: 'u-off', d: paths.frame }), paths.none && h('path', { class: 'u-none', d: paths.none }), paths.idle && h('path', { class: 'u-idle', d: paths.idle }),
    paths.use.map((d, i) => d && h('path', { class: `u-use u${i}`, d })),
    axis && dayLabels(cols, step, width, ctx));
}

const PARTS = [['use', 'In use'], ['idle', 'Online and idle'], ['off', 'Offline'], ['none', 'Not measured']];
const swatch = name => h('i', { class: `sw part-${name}` });
/** The values of the day under the pointer. */
const dayValues = c => h('dl', null, PARTS.map(([name, word]) => [word, name === 'none' ? c.lost + c.unseen : c[name], name]).filter(([, s]) => s >= 60).map(([word, s, name]) => [h('dt', null, swatch(name), word), h('dd', { class: 'n' }, duration(s))]),
  c.up > 0 && [h('dt', null, 'Load'), h('dd', { class: 'n' }, percentOf(c.busy / c.up))]);

/* ---- the page ---- */

const measuredIn = (cols, all) => Math.min(1, cols.reduce((s, c) => s + c.use + c.idle + c.off + c.unseen, 0) / all);

/**
 * One bar for all the time. The use starts at the left edge of `.counted`, and `.counted` has all the time
 * that counts. So a mark for a target can stand in `.counted` at `left: 60%`, and it needs nothing else.
 */
function timeBar(parts, measured, numbers = false) {
  const text = parts && percents([parts.use, parts.idle, parts.off, parts.unseen]), none = 1 - measured;
  const part = (name, share, i) => share >= 0.001 && h('i', { class: `part-${name}`, style: { 'flex-grow': String(r(share * 1000)) } }, numbers && share * measured > 0.1 && text[i]);
  return h('div', { class: `split spent${numbers ? ' tall' : ''}`, 'aria-hidden': 'true' },
    parts && h('div', { class: 'counted', style: { 'flex-grow': String(r(measured * 1000)) } }, part('use', parts.use, 0), part('idle', parts.idle, 1), part('none', parts.unseen, 3), part('off', parts.off, 2)),
    (!parts || none >= 0.002) && h('div', { class: 'none', style: { 'flex-grow': String(r((parts ? none : 1) * 1000)) } }));
}

/** An empty bar says "no load". So a load that nobody measured has the look of time that nobody measured. */
const loadBar = (owners, known) => h('div', { class: 'split load', 'aria-hidden': 'true' },
  known ? owners.map(({ owner, share }) => h('i', { class: owner, style: { width: `${r(share * 100)}%` } })) : h('div', { class: 'none' }));

function up(u, live, now) {
  if (live?.online === false) return live.last_seen_at == null ? 'offline' : `offline since ${when(live.last_seen_at, now)}`;
  if (u.up_since == null) return null;
  const s = now - u.up_since;
  return `up ${s < DAY ? duration(s) : plural(Math.floor(s / DAY), 'day')}`;
}

function row(u, live, { start, to, step, range }, ctx) {
  const parts = timeParts(u), cols = columns(u, { from: range.from, to }, step), owners = loadWords(u, Boolean(live?.yields)), named = owners.filter(o => o.share >= 0.005);
  // "Offline since" under the name says it all.
  const away = parts?.off === 1 && live?.online === false && live.last_seen_at < start;
  const late = u.tracked_since != null && u.tracked_since > start + HOUR;
  return h('section', { class: 'use', key: u.name, 'aria-label': u.name },
    h('div', { class: 'who' }, h('h2', null, h('a', { class: 'plain', href: machinePath(u.name) }, u.name)), h('small', null, up(u, live, ctx.now))),
    h('div', null, h('h3', null, 'Time'), timeBar(parts, measuredIn(cols, to - start)),
      !away && h('p', null, parts ? timeWords(parts).map(({ word, text }, i) => [i > 0 && ', ', i ? text : h('b', null, text), ` ${word}`]) : 'not measured'),
      late && h('small', null, `measured since ${when(u.tracked_since, ctx.now)}`)),
    h('div', null, h('h3', null, 'Load'), parts?.off !== 1 && loadBar(owners, u.load != null),
      u.load == null ? parts?.off !== 1 && h('p', { class: 'soft' }, 'not measured')
        : h('p', null, h('b', null, percentOf(u.load)), live?.threads ? ` of ${live.threads} threads` : ' of the threads'),
      named.length > 0 && h('small', null, named.map(({ owner, text }) => `${LOAD[owner]} ${text}`).join(', '))),
    h('div', { class: 'plot', draw: w => dayChart(cols, step, { axis: ctx.small }, w, ctx), ...ctx.pointer({ points: cols, from: cols[0]?.from, to: cols.at(-1)?.to, title: c => title(c, step, ctx.now), only: dayValues }) }));
}

function table(machines, { to, step, range }, ctx) {
  const all = machines.map(u => columns(u, { from: range.from, to }, step));
  const cell = c => {
    const known = c.use + c.idle + c.off + c.unseen;
    return !known || c.unseen > known / 2 ? 'not measured' : c.off > known * 0.999 ? 'offline' : percentOf(c.use / known);
  };
  return h('div', { class: 'scroll tall', tabindex: '0' }, h('table', { class: 'small' },
    h('thead', null, h('tr', null, [step === DAY ? 'Day' : 'Week', ...machines.map(u => u.name)].map((t, i) => h('th', { scope: 'col', class: i ? 'num' : null }, t)))),
    h('tbody', null, (all[0] || []).map((c, i) => h('tr', { key: c.key }, h('th', { scope: 'row', class: 'n' }, title(c, step, ctx.now)), all.map(cols => h('td', { class: 'n num' }, cell(cols[i]))))).reverse())));
}

/** The answer for all machines together, in one sentence and one bar. */
function team(use, { start, to, range }, ctx) {
  const parts = timeParts(use.team), young = start > range.from + HOUR;
  if (!parts) return h('p', { class: 'say' }, 'Nobody has measured our machines yet.');
  const [used, idle, off] = percents([parts.use, parts.idle, parts.off, parts.unseen]), cols = columns(use.team, { from: range.from, to }, DAY);
  const rest = [parts.idle >= 0.001 && ['online and idle', idle], parts.off >= 0.001 && ['offline', off]].filter(Boolean);
  return h('section', { class: 'team', 'aria-label': 'All machines' },
    h('p', { class: 'say' }, `${young ? `Since ${when(start, ctx.now)}` : USES[range.name][2]}, our machines were in use `, h('b', null, used), ' of the time.'),
    h('p', null, rest.length > 0 && `For ${rest.map(([word, text], i) => `${i ? 'for ' : ''}${text}${i ? '' : ' of it'} they were ${word}`).join(', and ')}. `,
      use.team.load != null && `While they were online, ${percentOf(use.team.load)} of their threads were busy.`),
    young && h('p', { class: 'soft' }, `We measure since then, for ${duration(to - start)}. So these are not the numbers of ${range.name === '1y' ? 'a year' : USES[range.name][0]} yet.`),
    timeBar(parts, measuredIn(cols, to - start), true),
    h('ul', { class: 'key' }, PARTS.map(([name, word]) => h('li', null, swatch(name), word))));
}

const COUNT = [
  ['In use', 'A filed job ran, or 5% of the threads or more were busy. On the Beam machine, also: somebody used the mouse or the keys in the last 30 minutes.'],
  ['Idle', 'The machine was online, and nothing of that was true.'],
  ['Load', 'How many of its threads were busy, as a mean over the time online. One small job keeps a machine in use, but the load stays low.'],
  ['Our machines', 'All that take jobs. A machine with more threads counts more.'],
];

export function usePage({ use, now: live, search }, ctx) {
  const name = readUse(search), range = { name, from: use.from }, step = name === '1y' ? WEEK : DAY, { machines } = use;
  const tracked = [use.team, ...machines].map(u => u.tracked_since).filter(t => t != null), start = Math.min(Math.max(use.from, tracked.length ? Math.min(...tracked) : use.from), use.to - 1);
  const view = { start, to: use.to, step, range }, known = u => live.machines.find(m => m.name === u.name), ours = u => { const m = known(u); return Boolean(m && (m.takes_jobs || m.yields)); };
  const rows = list => list.map(u => row(u, known(u), view, ctx)), other = machines.filter(u => !ours(u)), first = machines.filter(ours);
  const note = step === WEEK ? 'Each column is a week, and the time in use stands at its bottom.'
    : `Each column is a day${machines.some(u => u.hours) ? ', from midnight at the top to midnight. The more an hour stands out, the more of it was in use' : ', and the time in use stands at its bottom'}. The line below marks the weekends.`;
  return h('div', { class: 'uses' },
    h('div', { class: 'top' }, h('h1', null, 'Use of our machines'), ctx.age,
      h('nav', { class: 'seg', 'aria-label': 'Time range' }, Object.entries(USES).map(([key, [text]]) => h('a', { href: key === '7d' ? '/use' : `/use?range=${key}`, 'aria-current': key === name ? 'true' : null }, text)))),
    !machines.length ? h('p', { class: 'empty' }, 'No machine has sent data yet.') : [
      team(use, view, ctx),
      !ctx.small && h('div', { class: 'use heads', 'aria-hidden': 'true' }, h('div'), h('div', null, h('b', null, 'Time'), ' how much of it'), h('div', null, h('b', null, 'Load'), ' how many of the threads'),
        h('div', { class: 'plot', draw: w => h('svg', { width: w, height: 18 * ctx.scale }, dayLabels(columns(machines[0], { from: use.from, to: use.to }, step), step, w, ctx)) })),
      rows(first),
      other.length > 0 && [h('p', { class: 'apart soft', key: 'apart' }, 'Not in the numbers above, because they take no jobs:'), rows(other)],
      h('p', { class: 'soft note' }, note),
      h('details', { class: 'values', key: 'values', ontoggle: e => ctx.toggle('use-days', e.target.open) }, h('summary', null, `Time in use, each ${step === WEEK ? 'week' : 'day'} as a table`), ctx.open.has('use-days') && table([...first, ...other], view, ctx)),
      h('section', null, h('h2', { class: 'gap-top' }, 'How we count'), h('dl', { class: 'pairs count-words' }, COUNT.map(([word, text]) => [h('dt', null, word), h('dd', null, text)])))]);
}

/** The week of one machine in one line, for its own page. */
export function weekLine(m, now) {
  const parts = m.week && timeParts(m.week);
  if (!parts) return null;
  const since = m.week.tracked_since, young = since != null && since > now - WEEK + HOUR;
  return h('p', { class: 'week soft' }, `${young ? `Since ${when(since, now)}` : 'In the last 7 days'}: ${timeWords(parts).map(({ word, text }) => `${text} ${word}`).join(', ')}.`,
    m.week.load != null && ` Load: ${percentOf(m.week.load)} of the threads.`, ' ', h('a', { href: '/use' }, 'Use of all machines'));
}
