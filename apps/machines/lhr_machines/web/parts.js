// The pieces that more than one page uses: state marks, tags, the table of jobs and the charts.
// `ctx` has `now` (the time of the server), `scale` (the text size of the reader, 1 = normal),
// `measure` (the width of a bar label), `small` (a phone) and what the pointer does.

import { h } from './dom.js';
import {
  OWNERS, active, bytes, clock, duration, endText, exact, filer, fit, hasFailure, layoutBars, line, markText, notesOf, ownerAt, plural, range, reasonOf, runTime, short, stack, ticks,
  when,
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
};
const shape = name => h('path', { class: `shape ${SHAPES[name][0]}`, d: SHAPES[name][1] });
export const icon = name => h('svg', { class: 'icon', viewBox: '0 0 12 12', 'aria-hidden': 'true' }, shape(name));

const STATES = {
  queued: 'Queued', starting: 'Starting', running: 'Running', paused: 'Paused',
  finished: 'Finished', failed: 'Failed', stopped: 'Stopped', lost: 'Lost', unknown: 'Unknown',
};
export const state = job => h('span', { class: 'st' }, icon(job.state), STATES[job.state]);
export const look = text => h('span', { class: 'st' }, icon('look'), text);

const MARK_ICONS = { exclusive: 'exclusive', reserved: 'reserved', paused: 'paused', closed: 'closed', unknown: 'unknown' };
/** The mark of a machine. An exclusive machine gets a solid tag, because nobody else may start work there. */
export function markTag(mark, word) {
  if (mark.state === 'open') return word;
  return h('span', { class: `st mark ${mark.state}` }, icon(MARK_ICONS[mark.state]), word);
}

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

export const notes = job => notesOf(job).map(n => h('small', { title: n.text }, n.look && icon('look'), n.word));

// A phone shows a job as a block without column heads.
const phone = text => h('span', { class: 'phone' }, text);

const COLUMNS = [
  ['state', 'State'], ['number', 'Number'], ['job', 'Job'], ['who', 'Who'], ['started', 'Started'], ['time', 'Time'],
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
        cell('c-number n', h('a', { href: jobPath(job.id) }, job.id)),
        cell('c-job', h('a', { href: jobPath(job.id), class: 'plain', title: job.title }, short(job.title, 110)), tags(job), why && h('small', { title: why }, short(why, 140))),
        cell('c-who', job.person, h('small', null, short(filer(job), 80))),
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
  [['next', 'run', 45, 6, 2.4], ['ci', 'run', -45, 4, 1.7], ['wait', 'calm', 45, 6, 1.6], ['closed', 'calm', 45, 9, 2]].map(([id, color, turn, step, w]) =>
    h('pattern', { id: `p-${id}`, width: step, height: step, patternUnits: 'userSpaceOnUse', patternTransform: `rotate(${turn})` },
      h('rect', { class: `f-${color}`, width: w, height: step }))),
  h('linearGradient', { id: 'g-fade' }, h('stop', { offset: '0', 'stop-color': '#fff' }), h('stop', { offset: '1', 'stop-color': '#000' })),
  h('mask', { id: 'm-fade', maskContentUnits: 'objectBoundingBox' }, h('rect', { width: '1', height: '1', fill: 'url(#g-fade)' }))));

const THIN = ['next-late', 'wait-late'];
const spoken = (job, now) => [job.id, job.title, STATES[job.state], job.person, `${active(job) ? 'ends' : 'ended'} ${endText(job, now).text}`,
  job.needs.exclusive && 'exclusive', hasFailure(job) && job.units?.failed && `${plural(job.units.failed, 'run')} failed`].filter(Boolean).join(', ');

function jobBar(bar, top, ctx) {
  const k = ctx.scale, { job, pieces, label, cap } = bar, y = top + bar.row * 24 * k, tall = 20 * k;
  const edge = hasFailure(job) ? 'bad' : job.notes.includes('stalled') ? 'look' : null;
  const marks = [job.needs.exclusive && 'exclusive', ['failed', 'lost', 'paused'].includes(job.state) && job.state].filter(Boolean);
  const firm = pieces.filter(p => !THIN.includes(p.look) && p.look !== 'open' && p.look !== 'stub'), past = firm.filter(p => p.look !== 'next' && p.look !== 'wait');
  const on = label?.on ? `on-${label.on}` : '';
  const words = job.unfiled ? `Unfiled work, ${job.title}` : spoken(job, ctx.now);
  return h('a', { key: job.id, href: job.unfiled ? '#work' : jobPath(job.id), class: 'job', 'aria-label': words, 'data-tip': words },
    pieces.map(p => h('rect', {
      class: `b-${p.look}`, x: p.x, width: p.w, y: THIN.includes(p.look) ? y + 5 * k : y, height: THIN.includes(p.look) ? tall - 10 * k : tall,
    })),
    edge && past.length > 0 && h('rect', { class: `f-${edge}`, x: past[0].x, width: past.at(-1).x + past.at(-1).w - past[0].x, y: y + tall - 3 * k, height: 3 * k }),
    job.needs.exclusive && firm.length > 0 && h('rect', { class: 'frame', x: firm[0].x + 1, width: Math.max(1, firm.at(-1).x + firm.at(-1).w - firm[0].x - 2), y: y + 1, height: tall - 2 }),
    cap && h('path', { class: `cap ${cap.kind}`, d: `M${cap.x} ${y - 1}v${tall + 2}` }),
    label?.on === 'plate' && h('rect', { class: 'plate', x: label.x - 4 * k, width: ctx.measure(label.text) + (marks.length * 15 + 8) * k, y: y + 2, height: tall - 4 }),
    label && marks.map((name, i) => h('g', { class: on, transform: `translate(${label.x + i * 15 * k} ${y + 4 * k}) scale(${k})` }, shape(name))),
    label && h('text', { class: `t ${on}`, x: label.x + marks.length * 15 * k, y: y + 14.5 * k }, label.text));
}

/** What a person declared about the machine, as a strip along the time for which it holds. */
function markStrip(mark, words, x, { from, to, now, width }, y, ctx) {
  const k = ctx.scale, start = mark.from_at == null ? -Infinity : x(mark.from_at), stop = mark.until_at == null ? Infinity : x(Math.max(mark.until_at, now));
  if (start > width || stop <= 0 || from > now) return null;
  const x0 = Math.max(0, start), x1 = Math.min(width, Math.max(x0 + 4, stop));
  // The ends that the strip shows by itself need no words.
  const all = [words.who, (mark.until_at == null || mark.until_at > to) && words.end].filter(Boolean).join(', ');
  const pad = 7 * k, lead = 15 * k, rooms = [x1 - x0 - 2 * pad - lead, x0 - 2 * pad - lead, width - x1 - 2 * pad - lead];
  const where = rooms[0] >= Math.min(150 * k, ctx.measure(all)) ? 0 : rooms.indexOf(Math.max(...rooms));
  const shown = ctx.measure(all) <= rooms[where] ? all : fit(words.who, rooms[where], ctx.measure);
  const left = where === 0 ? x0 + pad : where === 2 ? x1 + pad : x0 - pad - lead - ctx.measure(shown);
  // The strip has no edge where it goes on beyond the chart.
  const a = start < 0 ? -4 : x0 + 0.5, b = stop > width ? width + 4 : x1 - 0.5, box = { x: a, width: Math.max(3, b - a), y: y + 0.5, height: 20 * k - 1 };
  return h('g', { class: `strip ${mark.state} ${where === 0 ? 'in' : 'out'}`, 'data-tip': [words.who, words.end].filter(Boolean).join(', ') },
    h('rect', box),
    mark.state === 'closed' && h('rect', { class: 'b-closed', ...box }),
    mark.state === 'closed' && h('rect', { class: 'plate', x: left - 4 * k, width: lead + ctx.measure(shown) + 8 * k, y: y + 2, height: 20 * k - 4 }),
    h('g', { transform: `translate(${left} ${y + 4 * k}) scale(${k})` }, shape(MARK_ICONS[mark.state])),
    h('text', { class: 't', x: left + lead, y: y + 14.5 * k }, shown));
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
 * Job bars over the load of a machine, on one time axis.
 * `points` are null for a machine that nobody measures.
 */
export function machineChart(opt, width, ctx) {
  const { from, to, now, threads, points, jobs, mark, yields, free, axis, loadHeight, maxRows } = opt, k = ctx.scale;
  const x = t => (t - from) / (to - from) * width, span = { from, to, now, width };
  const { bars, rows, hidden } = layoutBars(jobs, { ...span, free, measure: ctx.measure, scale: k, maxRows });
  const words = markText(mark, now, yields), person = mark.person || 'somebody', who = [words.word === 'Claimed' ? person : `${words.word}: ${person}`, words.why].filter(Boolean).join(', ');
  const strip = !['open', 'unknown'].includes(mark.state) && markStrip(mark, { who, end: words.end }, x, span, (axis ? 24 : 6) * k, ctx);
  const top = (axis ? 24 : 6) * k + (strip ? 25 * k : 0), barsEnd = top + rows * 24 * k + (hidden ? 18 * k : 0);
  const roof = barsEnd + 18 * k, floor = roof + loadHeight * k, height = Math.ceil(floor + 6 * k);
  const y = v => floor - Math.min(v, threads) / threads * (floor - roof), areas = stack(points, OWNERS, x, y);
  const gaps = points.filter(p => !p.owners && p.from < now && p.to > from);
  return h('svg', { width, height, viewBox: `0 0 ${width} ${height}`, role: 'group', 'aria-label': opt.label },
    h('path', { class: 'grid', d: ticks(from, to, width, 72 * k).map(t => `M${Math.round(x(t.t)) + 0.5} ${(axis ? 20 : 2) * k}V${floor}`).join('') }),
    gaps.length > 0 && h('path', { class: 'gap', d: gaps.map(p => `M${Math.max(0, x(p.from))} ${floor - 2 * k}H${Math.min(x(p.to), x(now))}`).join('') }),
    OWNERS.map(o => areas[o] && h('path', { class: `a-${ownerAt(o, yields)}`, d: areas[o] })),
    h('path', { class: 'limit', d: `M0 ${Math.round(roof) + 0.5}H${width}` }),
    h('path', { class: 'base', d: `M0 ${Math.round(floor) + 0.5}H${width}` }),
    now >= from && now <= to && h('path', { class: 'now', d: `M${x(now)} ${(axis ? 16 : 2) * k}V${floor + 4 * k}` }),
    h('text', { class: 'unit', x: width, y: roof - 5 * k, 'text-anchor': 'end' }, `${threads} threads`),
    strip,
    bars.map(b => jobBar(b, top, ctx)),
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
  filed: ['f-run', 'Filed job'], ci: ['hatch-ci', 'CI'], unfiled: ['f-look', 'Unfiled work'], people: ['f-calm', 'People’s own programs'], system: ['f-sys', 'System and services'],
  done: ['f-done', 'Ended job, red edge if something failed'], next: ['hatch-next', 'Estimate, thin to the late end'],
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
