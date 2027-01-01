// The first page: what needs a look, what each machine does, and what runs or waits.

import { h } from './dom.js';
import {
  PAST, active, between, bytes, bytesOf, date, degrees, duration, freeForPeople, freeText, fullestDisk, hottest, markText, measuredText, ownerAt, percent, plural, readPast,
  sortJobs, sparkPoints, threadCells, threads, when,
} from './logic.js';
import { claimBlock } from './claim.js';
import { axisLabels, icon, jobPath, jobTable, legend, look, machineChart, machinePath, markTag, moreJobs } from './parts.js';

const ATTENTION = 6;

function attention(items, ctx) {
  if (!items.length) return h('p', { class: 'calm-line' }, icon('finished'), 'Nothing needs a look.');
  const row = a => h('li', { key: `${a.job || a.machine} ${a.text}` },
    icon(a.level === 'bad' ? 'failed' : 'look'),
    a.job || a.machine ? h('a', { class: 'n', href: a.job ? jobPath(a.job) : machinePath(a.machine) }, a.job || a.machine) : h('span', { class: 'n' }, 'unknown'),
    h('span', { class: 'what' }, a.text, a.detail && h('span', { class: 'soft' }, `, ${a.detail}`)),
    h('time', { class: 'n soft' }, when(a.at, ctx.now)));
  const rest = items.slice(ATTENTION);
  return h('section', { class: 'attention', 'aria-label': 'Needs a look' },
    h('ul', null, items.slice(0, ATTENTION).map(row)),
    rest.length > 0 && h('details', null, h('summary', null, `${rest.length} more`), h('ul', null, rest.map(row))));
}

const cells = (m, dim) => {
  const columns = m.threads <= 24 ? m.threads : m.threads <= 64 ? m.threads / 2 : m.threads / 4;
  return h('div', { class: `cells ${dim ? 'dim' : ''}`, 'aria-hidden': 'true', style: { 'grid-template-columns': `repeat(${Math.ceil(columns)}, 1fr)`, 'max-width': `${Math.ceil(columns) * 0.5625}rem` } },
    threadCells(m.threads, m.sample.cpu.by_owner).map(owner => h('i', { class: ownerAt(owner, m.yields) })));
};

const base = mount => mount.split('/').filter(Boolean).at(-1);
function numbers(m, now) {
  const s = m.sample, silent = m.collector === 'silent', disk = fullestDisk(s.disks);
  const pairs = [
    ['CPU', `${threads(s.cpu.busy)} of ${m.threads}`],
    ['Memory', bytesOf(s.memory.used, s.memory.total)],
    ['GPU', s.gpu.length ? percent(s.gpu[0].util) : 'none'],
    ['Disk free', disk ? `${bytes(disk.total - disk.used)}${base(disk.mount) ? ` on ${base(disk.mount)}` : ''}` : 'unknown'],
    ['Hottest', degrees(hottest(s))],
    s.power && ['Clocks', [s.power.clocks, s.power.mode].filter(Boolean).join(', ') || 'unknown'],
  ].filter(Boolean);
  return [cells(m, silent), h('dl', { class: `kv ${silent ? 'dim' : ''}` },
    h('div', { class: 'wide' }, h('dt', null, 'Free'), h('dd', null, m.yields ? freeForPeople(m, now) : freeText(m.free, now))),
    pairs.map(([k, v]) => h('div', null, h('dt', null, k), h('dd', { class: 'n', title: v }, v))))];
}

function name(m, now) {
  const mark = markText(m.mark, now, m.yields), busy = measuredText(m, now), closed = m.mark.state !== 'open';
  return h('div', { class: 'who' },
    h('div', null, h('h2', null, h('a', { class: 'plain', href: machinePath(m.name) }, m.name)), h('small', null, m.role)),
    h('div', { class: 'use' }, markTag(m.mark, mark.word),
      closed && m.mark.person && h('small', null, [m.mark.person, mark.end].filter(Boolean).join(', ')),
      h('small', null, busy.look ? look(busy.text) : busy.text)));
}

function lane(m, jobs, view, ctx) {
  const mine = jobs.filter(j => j.machine === m.name), points = sparkPoints(m.spark, ctx.now);
  const opt = {
    ...view, now: ctx.now, threads: m.threads, points, jobs: mine, mark: m.mark, yields: m.yields,
    free: m.free, axis: ctx.small, loadHeight: 52, maxRows: 8, label: `Jobs and CPU load of ${m.name}`, more: `/jobs?state=active&machine=${encodeURIComponent(m.name)}`,
  };
  return h('section', { class: 'lane', key: m.name, 'aria-label': m.name },
    name(m, ctx.now),
    h('div', { class: 'plot', draw: w => machineChart(opt, w, ctx), ...ctx.pointer({ points, from: view.from, to: view.to, drag: false, yields: m.yields }) }),
    h('div', { class: 'facts' }, numbers(m, ctx.now)),
    m.yields && claimBlock(m, jobs, ctx));
}

function slimLane(m, jobs, ctx) {
  const mark = markText(m.mark, ctx.now, m.yields), busy = measuredText(m, ctx.now), held = m.mark.state !== 'open';
  return h('section', { class: 'lane slim', key: m.name, 'aria-label': m.name },
    h('div', { class: 'who' }, h('div', null, h('h2', null, h('a', { class: 'plain', href: machinePath(m.name) }, m.name)), h('small', null, m.role))),
    m.yields ? claimBlock(m, jobs, ctx)
      : h('div', null, markTag(m.mark, mark.word), held && h('span', { class: 'held' }, m.mark.reason), held && h('small', null, [m.mark.person, mark.since, mark.end].filter(Boolean).join(', '))),
    h('div', { class: 'facts soft' }, busy.look ? look(busy.text) : busy.text));
}

function ciLane(ci, ctx) {
  const last = ci?.last, passed = last?.conclusion === 'success';
  return h('section', { class: 'lane slim', key: 'GitHub CI', 'aria-label': 'GitHub CI' },
    h('div', { class: 'who' }, h('div', null, h('h2', null, 'GitHub CI'), h('small', null, 'Hosted runners'))),
    ci ? h('div', null, `${ci.running.length} running, ${ci.waiting ?? 'unknown'} waiting`,
      ci.running.map(r => h('small', null, h('a', { href: r.url }, r.title), ` ${[r.ref, r.actor, duration(between(r.started_at, ctx.now))].filter(Boolean).join(', ')}`)))
      : h('div', { class: 'soft' }, 'unknown'),
    h('div', { class: 'facts soft' }, last && h('span', { class: 'st' }, icon(passed ? 'finished' : 'failed'), `Last run ${passed ? 'passed' : last.conclusion}, ${when(last.at, ctx.now)}`)));
}

function offline(machines, ctx) {
  const names = machines.map(m => m.name);
  return h('section', { class: 'lane slim', key: 'offline', 'aria-label': 'Offline machines' },
    h('div', { class: 'who' }, h('div', null, h('h2', null, 'Offline'), h('small', null, plural(machines.length, 'machine')))),
    h('details', { class: 'span' }, h('summary', null, names.join(', ')),
      h('table', { class: 'small' }, h('thead', null, h('tr', null, ['Machine', 'What', 'Last seen'].map(t => h('th', { scope: 'col' }, t)))),
        h('tbody', null, machines.map(m => h('tr', { key: m.name }, h('th', { scope: 'row' }, h('a', { href: machinePath(m.name) }, m.name)), h('td', null, m.role), h('td', { class: 'n' }, m.last_seen_at == null ? 'unknown' : date(m.last_seen_at, ctx.now))))))));
}

export function nowPage({ now: data, search }, ctx) {
  const view = readPast(search, ctx.now), gone = m => m.online === false && m.collector === 'none';
  // The computer that everybody can claim comes first, because most members of the team look for it only.
  const machines = data.machines.toSorted((a, b) => Boolean(b.yields) - Boolean(a.yields));
  const measured = machines.filter(m => m.threads && m.sample && m.spark), away = machines.filter(gone);
  const other = machines.filter(m => !measured.includes(m) && !gone(m)), list = sortJobs(data.jobs.filter(active), null, ctx.now), more = data.machines.map(moreJobs).filter(Boolean);
  return [
    h('div', { class: 'top' }, h('h1', null, 'What is running'), ctx.age,
      h('nav', { class: 'seg', 'aria-label': 'Time before now' }, Object.entries(PAST).map(([key, [text]]) =>
        h('a', { href: key === '6h' ? '/' : `/?past=${key}`, 'aria-current': key === view.name ? 'true' : null }, text)))),
    attention(data.attention, ctx),
    h('div', { class: 'board' },
      other.filter(m => m.yields).map(m => slimLane(m, data.jobs, ctx)),
      measured.length > 0 && !ctx.small && h('div', { class: 'axis', key: 'axis', 'aria-hidden': 'true' }, h('div'), h('div', { class: 'plot', draw: w =>
        h('svg', { width: w, height: 24 * ctx.scale }, axisLabels({ ...view, now: ctx.now }, w, ctx)) }), h('div')),
      measured.map(m => lane(m, data.jobs, view, ctx)),
      other.filter(m => !m.yields).map(m => slimLane(m, data.jobs, ctx)),
      ciLane(data.ci, ctx),
      away.length > 0 && offline(away, ctx)),
    !data.machines.length && h('p', { class: 'empty' }, 'No machine has sent data yet.'),
    measured.length > 0 && h('div', { class: 'key-row' }, h('ul', { class: 'key' }, h('li', null, h('i', { class: 'sw cell' }), 'One small cell is one CPU thread')), legend('filed', 'ci', 'unfiled', measured.some(m => m.yields) && 'people', 'system', 'done', 'next')),
    h('section', null, h('h2', { class: 'gap-top' }, 'Running and waiting'),
      list.length ? jobTable(list, ctx, { label: 'Running and waiting jobs' }) : !more.length && h('p', { class: 'empty' }, 'No job runs or waits.'), more),
  ];
}
