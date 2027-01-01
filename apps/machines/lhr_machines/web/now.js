// The first page: what needs a look, what each machine does, and what runs or waits.

import { h } from './dom.js';
import { PAST, active, bytes, bytesOf, date, degrees, fullestDisk, hottest, ownerAt, percent, plural, readPast, sortJobs, sparkPoints, threadCells, threads, when } from './logic.js';
import { runBar } from './bars.js';
import { statusLine } from './claim.js';
import { axisLabels, icon, jobPath, jobTable, legend, machineChart, machinePath, moreJobs, pill } from './parts.js';

const ATTENTION = 6;

/** A job has the same parts as its bar: [icon] [person] [title], then what is wrong with it. */
function attention(items, jobs, ctx) {
  if (!items.length) return h('p', { class: 'calm-line' }, icon('finished'), 'Nothing needs a look.');
  const row = a => {
    const job = a.job && jobs.find(j => j.id === a.job);
    return h('li', { key: `${a.job || a.machine} ${a.text}` },
      icon(a.level === 'bad' ? 'failed' : 'look'),
      h('span', { class: 'of' }, job ? [pill(job.person), h('a', { href: jobPath(a.job), title: `${a.job}, ${job.title}` }, job.title)]
        : a.job || a.machine ? h('a', { class: a.job ? 'n' : null, href: a.job ? jobPath(a.job) : machinePath(a.machine) }, a.job || a.machine) : 'unknown'),
      h('span', { class: 'what' }, a.text, a.detail && h('span', { class: 'soft' }, `, ${a.detail}`)),
      h('time', { class: 'n soft' }, when(a.at, ctx.now)));
  };
  const rest = items.slice(ATTENTION);
  return h('section', { class: 'attention', 'aria-label': 'Needs a look' },
    h('ul', null, items.slice(0, ATTENTION).map(row)),
    rest.length > 0 && h('details', null, h('summary', null, `${rest.length} more`), h('ul', null, rest.map(row))));
}

/** One cell for each thread, in two rows. So the cells of each machine are equally high. */
const cells = m => h('div', { class: `cells${m.threads > 64 ? ' tight' : ''}`, 'aria-hidden': 'true', style: { 'grid-template-columns': `repeat(${Math.ceil(m.threads / 2)}, 1fr)`, 'max-width': `${Math.ceil(m.threads / 2) * 0.5625}rem` } },
  threadCells(m.threads, m.sample.cpu.by_owner).map(owner => h('i', { class: ownerAt(owner, m.yields) })));

const base = mount => mount.split('/').filter(Boolean).at(-1);
/** What the machine measures now, and nothing else. */
function numbers(m) {
  const s = m.sample;
  if (!s || !m.threads) return h('p', { class: 'soft' }, 'Not measured');
  const disk = fullestDisk(s.disks), pairs = [
    ['CPU', `${threads(s.cpu.busy)} of ${m.threads}`],
    ['Memory', bytesOf(s.memory.used, s.memory.total)],
    ['GPU', s.gpu.length ? percent(s.gpu[0].util) : 'none'],
    ['Disk free', disk ? `${bytes(disk.total - disk.used)}${base(disk.mount) ? ` on ${base(disk.mount)}` : ''}` : 'unknown'],
    ['Hottest', degrees(hottest(s))],
    s.power && ['Clocks', [s.power.clocks, s.power.mode].filter(Boolean).join(', ') || 'unknown'],
  ].filter(Boolean);
  return h('div', { class: m.collector === 'silent' || m.online === false ? 'dim' : null }, cells(m), h('dl', { class: 'kv' }, pairs.map(([k, v]) => h('div', null, h('dt', null, k), h('dd', { class: 'n', title: v }, v)))));
}

/** Each row has the same build: who may use it, what happens on it, and its numbers. Its height depends only on its bars. */
const lane = (name, { who, plot, facts }) => h('section', { class: 'lane', key: name, 'aria-label': name }, h('div', { class: 'who' }, who), h('div', { class: 'plot', ...plot }), h('div', { class: 'facts' }, facts));
const LOAD = 66;

function machineLane(m, jobs, view, ctx) {
  const measured = m.threads && m.spark, points = measured ? sparkPoints(m.spark, ctx.now) : null;
  const opt = {
    ...view, now: ctx.now, threads: m.threads, points, jobs: jobs.filter(j => j.machine === m.name), mark: m.mark, yields: m.yields, free: m.free,
    axis: ctx.small, loadHeight: LOAD, maxRows: 8, label: `Jobs and CPU load of ${m.name}`, more: `/jobs?state=active&machine=${encodeURIComponent(m.name)}`,
  };
  return lane(m.name, {
    who: [h('div', null, h('h2', null, h('a', { class: 'plain', href: machinePath(m.name) }, m.name)), h('small', null, m.role)), statusLine(m, jobs, ctx)],
    plot: { draw: w => machineChart(opt, w, ctx), ...ctx.pointer(points ? { points, from: view.from, to: view.to, drag: false, yields: m.yields } : { tips: true }) },
    facts: numbers(m),
  });
}

function ciLane(ci, view, ctx) {
  const last = ci?.last, passed = last?.conclusion === 'success';
  const opt = { ...view, now: ctx.now, points: null, bars: (ci?.running || []).map(r => runBar(r, ctx.now)), axis: ctx.small, maxRows: 8, label: 'Runs on GitHub', more: 'https://github.com/LonghornRacingElectric/lhre/actions' };
  return lane('GitHub CI', {
    who: [h('div', null, h('h2', null, 'GitHub CI'), h('small', null, 'Hosted runners')),
      h('div', { class: 'status' }, icon(ci ? (ci.running.length ? 'running' : 'open') : 'unknown'), h('span', null, ci ? (ci.running.length ? `${ci.running.length} running, ${ci.waiting ?? 'unknown'} waiting` : 'Nothing runs') : 'unknown'))],
    plot: { draw: w => machineChart(opt, w, ctx), ...ctx.pointer({ tips: true }) },
    facts: last && h('p', { class: 'soft' }, h('span', { class: 'st' }, icon(passed ? 'finished' : 'failed'), `Last run ${passed ? 'passed' : last.conclusion}, ${when(last.at, ctx.now)}`)),
  });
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
  const rank = m => m.yields ? 0 : m.threads && m.spark ? 1 : 2, machines = data.machines.filter(m => !gone(m)).toSorted((a, b) => rank(a) - rank(b)), away = data.machines.filter(gone);
  const list = sortJobs(data.jobs.filter(active), null, ctx.now), more = data.machines.map(moreJobs).filter(Boolean);
  return [
    h('div', { class: 'top' }, h('h1', null, 'What is running'), ctx.age,
      h('nav', { class: 'seg', 'aria-label': 'Time before now' }, Object.entries(PAST).map(([key, [text]]) =>
        h('a', { href: key === '6h' ? '/' : `/?past=${key}`, 'aria-current': key === view.name ? 'true' : null }, text)))),
    attention(data.attention, data.jobs, ctx),
    h('div', { class: 'board' },
      machines.length > 0 && !ctx.small && h('div', { class: 'axis', key: 'axis', 'aria-hidden': 'true' }, h('div'), h('div', { class: 'plot', draw: w =>
        h('svg', { width: w, height: 24 * ctx.scale }, axisLabels({ ...view, now: ctx.now }, w, ctx)) }), h('div')),
      machines.map(m => machineLane(m, data.jobs, view, ctx)),
      ciLane(data.ci, view, ctx),
      away.length > 0 && offline(away, ctx)),
    !data.machines.length && h('p', { class: 'empty' }, 'No machine has sent data yet.'),
    machines.some(m => m.spark) && h('div', { class: 'key-row' }, h('ul', { class: 'key' }, h('li', null, h('i', { class: 'sw cell' }), 'One small cell is one CPU thread')), legend('filed', 'ci', 'unfiled', machines.some(m => m.yields) && 'people', 'system')),
    h('section', null, h('h2', { class: 'gap-top' }, 'Running and waiting'),
      list.length ? jobTable(list, ctx, { label: 'Running and waiting jobs' }) : !more.length && h('p', { class: 'empty' }, 'No job runs or waits.'), more),
  ];
}
