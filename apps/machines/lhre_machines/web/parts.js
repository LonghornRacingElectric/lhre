// The pieces that more than one page uses: state marks, tags, the table of jobs and the charts.
// `ctx` has `now` (the time of the server), `scale` (the text size of the reader, 1 = normal),
// `measure` (the width of a bar label), `small` (a phone) and what the pointer does.

import { h } from './dom.js';
import { CI, iconOf } from './bars.js';
import {
  OWNERS, active, bytes, duration, endText, exact, filer, notesOf, ownerAt, plural, range, reasonOf, runTime, short, when,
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
  left: ['ink line', 'M7.5 2.5L4 6l3.5 3.5'],
  right: ['ink line', 'M4.5 2.5L8 6l-3.5 3.5'],
  minus: ['ink line', 'M2.5 6h7'],
  plus: ['ink line', 'M2.5 6h7M6 2.5v7'],
  sun: ['ink line', 'M6 4a2 2 0 1 0 0 4a2 2 0 1 0 0-4M6 .6v1.4M6 10v1.4M.6 6H2M10 6h1.4M2.2 2.2l1 1M8.8 8.8l1 1M9.8 2.2l-1 1M3.2 8.8l-1 1'],
  moon: ['ink', 'M7.6 1.2A5 5 0 1 0 10.9 7.6A4.4 4.4 0 0 1 7.6 1.2'],
};
export const shape = name => h('path', { class: `shape ${SHAPES[name][0]}`, d: SHAPES[name][1] });
export const icon = name => h('svg', { class: 'icon', viewBox: '0 0 12 12', 'aria-hidden': 'true' }, shape(name));

export const STATES = {
  queued: 'Queued', starting: 'Starting', running: 'Running', paused: 'Paused',
  finished: 'Finished', failed: 'Failed', stopped: 'Stopped', lost: 'Lost', unknown: 'Unknown',
};
export const state = job => h('span', { class: 'st' }, icon(iconOf(job)), STATES[job.state]);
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

/* ---- what the charts need ---- */

/** The fills that svg needs by name. They stand once in the page. */
export const patterns = () => h('svg', { class: 'defs', 'aria-hidden': 'true', width: '0', height: '0' }, h('defs', null,
  [['next', 'next-line', 45, 6, 2, 'next-pale'], ['ci', 'run', -45, 4, 1.7], ['wait', 'wait-line', 45, 6, 2, 'wait-pale'], ['closed', 'wait-line', -45, 6, 2, 'wait-pale'], ['none', 'edge', 45, 4, 1]].map(([id, color, turn, step, w, pale]) =>
    h('pattern', { id: `p-${id}`, width: step, height: step, patternUnits: 'userSpaceOnUse', patternTransform: `rotate(${turn})` },
      pale && h('rect', { class: `f-${pale}`, width: step, height: step }), h('rect', { class: `f-${color}`, width: w, height: step }))),
  h('linearGradient', { id: 'g-fade' }, h('stop', { offset: '0', 'stop-color': '#fff' }), h('stop', { offset: '1', 'stop-color': '#000' })),
  h('mask', { id: 'm-fade', maskContentUnits: 'objectBoundingBox' }, h('rect', { width: '1', height: '1', fill: 'url(#g-fade)' }))));

const KEY = {
  filed: ['f-run', 'Filed job'], ci: ['hatch-ci', 'CI'], unfiled: ['f-look', 'Unfiled work'], people: ['f-calm', 'People\u2019s own programs'], system: ['f-sys', 'System and services'], none: ['part-none', 'Not measured'],
  next: ['hatch-next', 'Time to come'], alone: ['framed', 'Job that must run alone'],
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
