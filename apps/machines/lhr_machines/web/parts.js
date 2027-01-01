// The pieces that more than one page uses: state marks, tags, the table of jobs and the charts.
// `ctx` has `now` (the time of the server), `scale` (the text size of the reader, 1 = normal),
// `measure` (the width of a bar label), `small` (a phone) and what the pointer does.

import { h } from './dom.js';
import { CI, SIZE, layoutBars, machineBars, tones } from './bars.js';
import {
  OWNERS, active, bytes, clock, duration, endText, exact, filer, hasFailure, line, markText, notesOf, ownerAt, plural, range, reasonOf, runTime, short, stack, ticks, when,
} from './logic.js';

export const jobPath = id => `/j/${encodeURIComponent(id)}`;
export const machinePath = name => `/m/${encodeURIComponent(name)}`;

/* ---- marks: always a shape and a word, the color comes second ---- */

const SHAPES = {
  running: ['run', 'M1 6a5 5 0 1 0 10 0a5 5 0 1 0-10 0'],
  starting: ['run line', 'M1.8 6a4.2 4.2 0 1 0 8.4 0a4.2 4.2 0 1 0-8.4 0M6 3.6V6h2'],
  queued: ['calm line', 'M1.8 6a4.2 4.2 0 1 0 8.4 0a4.2 4.2 0 1 0-8.4 0'],
  paused: ['calm', 'M2 1.5h3v9H2zM7 1.5h3v9H7z'],
  finished: ['calm line', 'M1.5 6.5l3 3 6-7'],
  failed: ['bad line', 'M2 2l8 8M10 2l-8 8'],
  stopped: ['calm', 'M1.8 1.8h8.4v8.4H1.8z'],
  lost: ['bad line', 'M3 4.2C3 .4 9 .4 9 4.2C9 6.2 6 5.9 6 8M6 9.6v1.9'],
  unknown: ['calm line', 'M3 4.2C3 .4 9 .4 9 4.2C9 6.2 6 5.9 6 8M6 9.6v1.9'],
  look: ['look', 'M6 .8l5.4 10H.6z'],
  exclusive: ['ink', 'M2 5.2h8v6H2zM3.2 5.4V3.6a2.8 2.8 0 0 1 5.6 0v1.8H7.3V3.7a1.3 1.3 0 0 0-2.6 0v1.7z'],
  reserved: ['ink', 'M6 1a2.5 2.5 0 1 0 0 5a2.5 2.5 0 0 0 0-5M1.2 11.2c0-2.8 2-4.2 4.8-4.2s4.8 1.4 4.8 4.2z'],
  closed: ['ink line', 'M1.5 6a4.5 4.5 0 1 0 9 0a4.5 4.5 0 1 0-9 0M2.9 9.1l6.2-6.2'],
  open: ['calm line', 'M2.6 5.8h6.8v4.8H2.6zM4 5.6V3.4a2 2 0 0 1 3.9-.6'],
  off: ['calm line', 'M2.5 6h7'],
};
const shape = name => h('path', { class: `shape ${SHAPES[name][0]}`, d: SHAPES[name][1] });
export const icon = name => h('svg', { class: 'icon', viewBox: '0 0 12 12', 'aria-hidden': 'true' }, shape(name));

const STATES = {
  queued: 'Queued', starting: 'Starting', running: 'Running', paused: 'Paused',
  finished: 'Finished', failed: 'Failed', stopped: 'Stopped', lost: 'Lost', unknown: 'Unknown',
};
export const state = job => h('span', { class: 'st' }, icon(job.state), STATES[job.state]);
export const look = text => h('span', { class: 'st' }, icon('look'), text);

/** A person, in the same shape on each page. CI has its own shape in the same place. */
export const pill = person => h('span', { class: person === CI ? 'pill ci' : 'pill', title: person || 'nobody knows who' }, person || '?');

/** A path that breaks after a slash. */
export const path = text => text.split(/(?<=\/)/).flatMap((part, i) => i ? [h('wbr'), part] : [part]);

export const tags = job => [
  job.needs.exclusive && [' ', h('span', { class: 'tag solid' }, icon('exclusive'), 'exclusive')],
  job.personal && [' ', h('span', { class: 'tag' }, 'personal')],
  job.needs.spare && [' ', h('span', { class: 'tag' }, 'spare')],
];

/* ---- the table of jobs ---- */

export function progress(job) {
  const u = job.units;
  if (!u) return job.state === 'queued' ? null : h('span', { class: 'soft' }, 'no count');
  const share = n => `${Math.min(100, Math.max(0, u.total ? n / u.total * 100 : 0))}%`, done = u.done ?? 'unknown';
  return h('span', { class: 'prog' },
    h('span', { class: 'bar', 'aria-hidden': 'true' },
      h('i', { style: { width: share(u.done) } }),
      u.failed > 0 && h('i', { class: 'bad', style: { width: `max(3px, ${share(u.failed)})`, left: `min(${share(u.done - u.failed)}, 100% - 3px)` } })),
    h('span', { class: 'n' }, u.total == null ? `${done} done` : `${done} of ${u.total}`, u.failed > 0 && h('b', { class: 'badtext' }, `, ${u.failed} failed`)));
}

/** The notes of a job. Its end stands in a column of its own, so the note about it would say it twice. */
export const notes = job => notesOf(job).filter(n => n.key !== 'past_end').map(n => h('small', { title: n.text }, n.look && icon('look'), n.word));

// A phone shows a job as a block without column heads.
const phone = text => h('span', { class: 'phone' }, text);

const COLUMNS = [
  ['state', 'State'], ['who', 'Who'], ['job', 'Job'], ['number', 'Number'], ['started', 'Started'], ['time', 'Time'],
  ['ends', 'Ends'], ['runs', 'Runs done'], ['memory', 'Peak memory'],
];

/** `sortLink(key)` gives the address and the direction of a sort. Without it the heads are plain text. */
export function jobTable(jobs, ctx, { label, sortLink = null }) {
  const { now } = ctx, cell = (name, ...kids) => h('td', { role: 'cell', class: name }, kids);
  return h('div', { class: 'scroll' }, h('table', { class: 'jobs', role: 'table', 'aria-label': label },
    h('thead', { role: 'rowgroup' }, h('tr', { role: 'row' }, COLUMNS.map(([key, text]) => {
      const sort = sortLink?.(key);
      return h('th', { role: 'columnheader', scope: 'col', class: `c-${key}`, 'aria-sort': sort?.dir || null },
        sort ? h('a', { href: sort.href }, text, sort.dir && h('span', { class: 'dir', 'aria-hidden': 'true' }, sort.dir === 'ascending' ? '↑' : '↓')) : text);
    }))),
    h('tbody', { role: 'rowgroup' }, jobs.map(job => {
      const end = endText(job, now), why = reasonOf(job);
      return h('tr', { role: 'row', key: job.id },
        cell('c-state', state(job), notes(job)),
        cell('c-who', pill(job.person), h('small', null, short(filer(job), 80))),
        cell('c-job', h('a', { href: jobPath(job.id), class: 'plain', title: job.title }, short(job.title, 110)), tags(job), why && h('small', { title: why }, short(why, 140))),
        cell('c-number n', h('a', { href: jobPath(job.id) }, job.id)),
        cell('c-started n', job.started_at == null ? h('span', { class: 'soft' }, `filed ${when(job.filed_at, now)}`) : [phone('Started '), when(job.started_at, now)]),
        cell('c-time n', job.started_at != null && duration(runTime(job, now))),
        cell('c-ends', phone(active(job) ? 'Ends ' : 'Ended '), h('span', { class: 'n' }, end.text), end.note && h('small', null, end.late && icon('look'), end.note)),
        cell('c-runs', progress(job)),
        cell('c-memory n', job.used.memory_peak != null && bytes(job.used.memory_peak)));
    }))));
}

/** The jobs of a machine that the answer leaves out, because the server sends at most 200 for each. */
export const moreJobs = m => m.more > 0 && h('p', { class: 'more-jobs', key: `more ${m.name}` }, 'and ', h('a', { href: `/jobs?machine=${encodeURIComponent(m.name)}` }, `${plural(m.more, 'more job')} on ${m.name}`));

/* ---- charts ---- */

/** The fills that svg needs by name. They stand once in the page. */
export const patterns = () => h('svg', { class: 'defs', 'aria-hidden': 'true', width: '0', height: '0' }, h('defs', null,
  [['next', 'next-line', 45, 6, 2, 'next-pale'], ['ci', 'run', -45, 4, 1.7], ['wait', 'wait-line', 45, 6, 2, 'wait-pale'], ['closed', 'wait-line', -45, 6, 2, 'wait-pale'], ['none', 'edge', 45, 4, 1]].map(([id, color, turn, step, w, pale]) =>
    h('pattern', { id: `p-${id}`, width: step, height: step, patternUnits: 'userSpaceOnUse', patternTransform: `rotate(${turn})` },
      pale && h('rect', { class: `f-${pale}`, width: step, height: step }), h('rect', { class: `f-${color}`, width: w, height: step }))),
  h('linearGradient', { id: 'g-fade' }, h('stop', { offset: '0', 'stop-color': '#fff' }), h('stop', { offset: '1', 'stop-color': '#000' })),
  h('mask', { id: 'm-fade', maskContentUnits: 'objectBoundingBox' }, h('rect', { width: '1', height: '1', fill: 'url(#g-fade)' }))));

const spoken = (bar, now) => {
  const { job, mark } = bar;
  if (mark) return [markText(mark, now).word, bar.person, bar.title, markText(mark, now).since, markText(mark, now).end].filter(Boolean).join(', ');
  return (job ? [job.id, job.title, STATES[job.state], job.person, `${active(job) ? 'ends' : 'ended'} ${endText(job, now).text}`,
    job.needs.exclusive && 'exclusive', hasFailure(job) && job.units?.failed && `${plural(job.units.failed, 'run')} failed`] : [...bar.words, bar.fact]).filter(Boolean).join(', ');
};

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
  const k = ctx.scale, { pieces, cap } = bar, y = top + bar.row * 24 * k, tall = 20 * k, words = spoken(bar, ctx.now);
  const firm = pieces.filter(p => !p.look.endsWith('-late') && p.look !== 'open' && p.look !== 'stub'), past = firm.filter(p => p.look !== 'next' && p.look !== 'wait');
  return h(bar.href ? 'a' : 'g', { key: bar.key, href: bar.href, class: `job ${bar.kind}`, 'aria-label': words, role: bar.href ? null : 'img', 'data-tip': words },
    pieces.map((p, i) => [h('rect', { class: `b-${p.look}`, x: p.x, width: p.w, y, height: tall }), !FILLED.includes(p.look) && h('path', { class: `o-${p.look}`, d: outline(p, y, tall, i > 0, i < pieces.length - 1) })]),
    bar.edge && past.length > 0 && h('rect', { class: `f-${bar.edge}`, x: past[0].x, width: past.at(-1).x + past.at(-1).w - past[0].x, y: y + tall - 3 * k, height: 3 * k }),
    bar.alone && firm.length > 0 && h('rect', { class: 'frame', x: firm[0].x + 1, width: Math.max(1, firm.at(-1).x + firm.at(-1).w - firm[0].x - 2), y: y + 1, height: tall - 2 }),
    cap && h('path', { class: `cap ${cap.kind}`, d: `M${cap.x} ${y - 1}v${tall + 2}` }),
    bar.label && barLabel(bar, y, tall, ctx));
}

const nowTag = (x, now, width, k) => {
  const half = 34 * k, at = Math.min(Math.max(x, half), width - half);
  return h('g', { class: 'nowtag' }, h('rect', { x: at - half, y: 0, width: 2 * half, height: 17 * k, rx: 2 }),
    h('text', { x: at, y: 12.5 * k, 'text-anchor': 'middle' }, clock(now)));
};

/** The hours over a chart, with the present time. */
export function axisLabels({ from, to, now }, width, ctx) {
  const k = ctx.scale, x = t => (t - from) / (to - from) * width, live = now >= from && now <= to;
  return [
    ticks(from, to, width, 72 * k).filter(t => !live || Math.abs(x(t.t) - x(now)) > 62 * k).map(t => {
      const at = x(t.t), half = t.text.length * 3.7 * k, side = at < half ? 'start' : at > width - half ? 'end' : 'middle';
      return h('text', { x: side === 'start' ? 0 : side === 'end' ? width : at, y: 12.5 * k, 'text-anchor': side }, t.text);
    }),
    live && nowTag(x(now), now, width, k),
  ];
}

/**
 * All that a machine did, over its load, on one time axis. `points` are null for a machine that nobody
 * measures, and then the load has no place. `unit` says how many threads the top of the load is.
 */
export function machineChart(opt, width, ctx) {
  const { from, to, now, threads, points, yields, axis, unit, loadHeight, maxRows } = opt, k = ctx.scale;
  const x = t => (t - from) / (to - from) * width, span = { from, to, now, width };
  const { bars, rows, hidden } = layoutBars(opt.bars || machineBars(opt), { ...span, measure: ctx.measure, scale: k, maxRows });
  const top = (axis ? 24 : 12) * k, barsEnd = top + Math.max(1, rows) * 24 * k + (hidden ? 18 * k : 0);
  const roof = barsEnd + (unit ? 18 : 4) * k, floor = points ? roof + loadHeight * k : barsEnd, height = Math.ceil(floor + (points ? 12 : 8) * k);
  const grid = h('path', { class: 'grid', d: ticks(from, to, width, 72 * k).map(t => `M${Math.round(x(t.t)) + 0.5} ${(axis ? 20 : 2) * k}V${floor}`).join('') });
  const load = () => {
    const y = v => floor - Math.min(v, threads) / threads * (floor - roof), areas = stack(points, OWNERS, x, y), gaps = points.filter(p => !p.owners && p.from < now && p.to > from);
    return [
      gaps.length > 0 && h('path', { class: 'gap', d: gaps.map(p => `M${Math.max(0, x(p.from))} ${floor - 2 * k}H${Math.min(x(p.to), x(now))}`).join('') }),
      OWNERS.map(o => areas[o] && h('path', { class: `a-${ownerAt(o, yields)}`, d: areas[o] })),
      h('path', { class: 'limit', d: `M0 ${Math.round(roof) + 0.5}H${width}` }), h('path', { class: 'base', d: `M0 ${Math.round(floor) + 0.5}H${width}` }),
    ];
  };
  return h('svg', { width, height, viewBox: `0 0 ${width} ${height}`, role: 'group', 'aria-label': opt.label },
    grid, points && load(),
    now >= from && now <= to && h('path', { class: 'now', d: `M${x(now)} ${(axis ? 16 : 2) * k}V${floor + 4 * k}` }),
    points && unit && h('text', { class: 'unit', x: width, y: roof - 5 * k, 'text-anchor': 'end' }, `${threads} threads`),
    bars.map(b => drawBar(b, top, ctx)),
    hidden > 0 && h('a', { href: opt.more, class: 'more' }, h('text', { class: 't', x: Math.min(width, Math.max(0, x(now))) + 7 * k, y: barsEnd - 4 * k }, `${plural(hidden, 'more job')}`)),
    axis && axisLabels(span, width, ctx));
}

/** A small chart of one value, on the axis of the chart above it. */
export function lineChart({ points, valueOf, max, from, to, now }, width, ctx) {
  const k = ctx.scale, height = 46 * k, x = t => (t - from) / (to - from) * width, y = v => height - 1 - Math.min(v, max) / max * (height - 4);
  return h('svg', { width, height, viewBox: `0 0 ${width} ${height}`, 'aria-hidden': 'true' },
    h('path', { class: 'grid', d: ticks(from, to, width, 72 * k).map(t => `M${Math.round(x(t.t)) + 0.5} 0V${height}`).join('') }),
    h('path', { class: 'under', d: stack(points.map(p => ({ ...p, owners: valueOf(p) == null ? null : { v: Math.min(valueOf(p), max) } })), ['v'], x, y).v }),
    h('path', { class: 'limit', d: `M0 ${Math.round(y(max)) - 0.5}H${width}` }),
    h('path', { class: 'base', d: `M0 ${height - 0.5}H${width}` }),
    h('path', { class: 'curve', d: line(points, valueOf, x, y) }),
    now >= from && now <= to && h('path', { class: 'now', d: `M${x(now)} 0V${height}` }));
}

const KEY = {
  filed: ['f-run', 'Filed job'], ci: ['hatch-ci', 'CI'], unfiled: ['f-look', 'Unfiled work'], people: ['f-calm', 'People\u2019s own programs'], system: ['f-sys', 'System and services'],
};
export const legend = (...names) => h('ul', { class: 'key' }, names.filter(Boolean).map(n => h('li', null, h('i', { class: `sw ${KEY[n][0]}` }), KEY[n][1])));

export const OWNER_WORDS = { filed: 'Filed', ci: 'CI', unfiled: 'Unfiled', people: 'People', system: 'System' };
const total = point => OWNERS.reduce((sum, o) => sum + point.owners[o], 0);
/** The values under the pointer. */
export const readout = (point, now, yields) => [
  h('b', null, range(point.from, point.to, now)),
  point.owners ? h('dl', null, ['filed', 'ci', 'unfiled', 'system'].map(o => ownerAt(o, yields)).map(o => [h('dt', null, h('i', { class: `sw ${KEY[o][0]}` }), OWNER_WORDS[o]), h('dd', { class: 'n' }, exact(point.owners[o === 'people' ? 'unfiled' : o]))]),
    h('dt', null, 'All'), h('dd', { class: 'n' }, `${exact(total(point))} threads`),
    point.most > total(point) + 0.5 && [h('dt', null, 'At most'), h('dd', { class: 'n' }, `${exact(point.most)} threads`)]) : h('p', null, 'No data came in this time.'),
];
