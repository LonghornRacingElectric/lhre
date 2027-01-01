// The list of all jobs. Each filter, the time and the sort are in the address.

import { h } from './dom.js';
import { SPANS, fromField, jobsPath, plural, readFilters, sortJobs, toField, views } from './logic.js';
import { jobTable } from './parts.js';

const STATES = [
  ['', 'Any state'], ['active', 'Running and waiting'], ['failures', 'With failures'], ['queued', 'Queued'], ['starting', 'Starting'], ['running', 'Running'],
  ['paused', 'Paused'], ['finished', 'Finished'], ['failed', 'Failed'], ['stopped', 'Stopped'], ['lost', 'Lost'],
];

const choice = (label, value, options, pick) => h('select', { 'aria-label': label, class: value ? 'set' : null, value, onchange: e => pick(e.target.value) },
  options.map(([key, text]) => h('option', { key, value: key }, text)));

const same = (a, b) => jobsPath({ ...a, sort: null }) === jobsPath({ ...b, sort: null });

function filterBar(f, { people, machines, me }, ctx) {
  const set = change => ctx.go(jobsPath({ ...f, ...change }));
  const named = (all, one, any) => [['', any], ...[...new Set([...all, ...(one ? [one] : [])])].sort().map(n => [n, n])];
  const custom = Boolean(f.from || f.to), edge = (key, label) => h('input', { type: 'datetime-local', 'aria-label': label, value: f[key] || '', onchange: e => set({ [key]: fromField(e.target.value) == null ? null : e.target.value }) });
  return h('div', { class: 'filters' },
    h('nav', { class: 'seg', 'aria-label': 'Saved views' }, views(me?.person, ctx.now).map(([text, filters]) =>
      h('a', { key: text, href: jobsPath(filters), 'aria-current': same(f, filters) ? 'true' : null }, text))),
    choice('Person', f.person || '', named(people, f.person, 'Any person'), person => set({ person })),
    choice('Machine', f.machine || '', named(machines, f.machine, 'Any machine'), machine => set({ machine })),
    choice('State', f.state || '', STATES, state => set({ state })),
    choice('Time', custom ? 'custom' : f.time || '', [['', 'Any time'], ...Object.entries(SPANS).map(([key, [text]]) => [key, text]), ['custom', 'From and to']],
      time => set(time === 'custom' ? { time: null, from: toField(ctx.now - 86400), to: toField(ctx.now) } : { time, from: null, to: null })),
    custom && h('span', { class: 'edges' }, edge('from', 'From'), ' to ', edge('to', 'To')),
    h('form', { class: 'find', role: 'search', onsubmit: e => { e.preventDefault(); set({ q: e.target.elements.q.value.trim() }); } },
      h('input', { name: 'q', type: 'search', 'aria-label': 'Text in the job', placeholder: 'Text', value: f.q || '' })),
    !same(f, {}) && h('a', { href: '/jobs' }, 'Clear'));
}

export function jobsPage({ list, now, me, search }, ctx) {
  const f = readFilters(search), jobs = sortJobs(list?.jobs || [], f.sort, ctx.now);
  const people = [...(now?.jobs || []), ...jobs].map(j => j.person), machines = (now?.machines || []).filter(m => m.takes_jobs).map(m => m.name);
  const sortLink = key => {
    const up = f.sort === key, down = f.sort === `-${key}`;
    return { href: jobsPath({ ...f, sort: down ? key : up ? null : `-${key}` }), dir: up ? 'ascending' : down ? 'descending' : null };
  };
  return [
    h('div', { class: 'top' }, h('h1', null, 'Jobs'), list && h('span', { class: 'soft' }, list.before ? `${plural(jobs.length, 'job')}, more below` : plural(jobs.length, 'job')), ctx.age),
    filterBar(f, { people, machines, me }, ctx),
    !list ? null : jobs.length ? jobTable(jobs, ctx, { label: 'Jobs', sortLink }) : h('p', { class: 'empty' }, same(f, {}) ? 'No job was filed yet.' : 'No job fits these filters.'),
    list?.before && h('p', null, h('button', { class: 'plainbutton', disabled: list.loading, onclick: ctx.more }, list.loading ? 'Loading' : 'Load more')),
  ];
}
