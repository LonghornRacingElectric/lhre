// The first page: what needs a look, what each machine does, and what runs or waits.

import { h } from './dom.js';
import { active, bytes, bytesOf, date, fullestDisk, gpuText, hottestText, ownerAt, plural, sortJobs, sparkPoints, threadCells, threads, when } from './logic.js';
import { axisTools } from './axis.js';
import { machineBars, runBar } from './bars.js';
import { axisLabels, loadOf, machineChart, withWords } from './chart.js';
import { statusLine } from './claim.js';
import { icon, jobPath, jobTable, legend, machinePath, moreJobs, pill } from './parts.js';
import { around, isPast, joinPoints, viewQuery } from './view.js';

/** The time that the page shows without a time in its address. */
export const USUAL = '6h';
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
  const disk = fullestDisk(s.disks), gpu = gpuText(s), heat = hottestText(s), pairs = [
    ['CPU', `${threads(s.cpu.busy)} of ${m.threads}`],
    ['Memory', bytesOf(s.memory.used, s.memory.total)],
    ['GPU', gpu.text, gpu.all],
    ['Disk free', disk ? `${bytes(disk.total - disk.used)}${base(disk.mount) ? ` on ${base(disk.mount)}` : ''}` : 'unknown'],
    ['Hottest', heat.text, heat.all],
    s.power && ['Clocks', [s.power.clocks, s.power.mode].filter(Boolean).join(', ') || 'unknown'],
  ].filter(Boolean);
  return h('div', { class: m.collector === 'silent' || m.online === false ? 'dim' : null }, cells(m), h('dl', { class: 'kv' }, pairs.map(([k, v, all]) => h('div', null, h('dt', null, k), h('dd', { class: 'n', title: all || v }, v)))));
}

/** Each row has the same build: who may use it, what happens on it, and its numbers. Its height depends only on its bars. */
const lane = (name, { who, plot, facts }) => h('section', { class: 'lane', key: name, 'aria-label': name }, h('div', { class: 'who' }, who), h('div', { class: 'plot', ...plot }), h('div', { class: 'facts' }, facts));
const LOAD = 66;

function machineLane(m, fresh, { jobs, parts, marks }, view, ctx) {
  const mine = jobs.filter(j => j.machine === m.name), bars = withWords(machineBars({ mark: m.mark, marks: marks(m.name), yields: m.yields, jobs: mine, free: m.free, now: ctx.now }), ctx.now);
  const load = m.threads && m.collector !== 'none' ? loadOf(joinPoints(parts, piece => piece.points(m.name), m.spark ? sparkPoints(m.spark, ctx.now) : [], ctx.now), m.threads) : null;
  const opt = {
    view, now: ctx.now, load, bars, yields: m.yields, memory: ctx.memory(m.name), axis: ctx.small, loadHeight: LOAD, maxRows: 8, label: `Jobs and CPU load of ${m.name}`,
    more: `/jobs?machine=${encodeURIComponent(m.name)}&${viewQuery({ from: view.from, to: view.to }).slice(1)}`,
  };
  return lane(m.name, {
    who: [h('div', null, h('h2', null, h('a', { class: 'plain', href: machinePath(m.name) }, m.name)), h('small', null, m.role)), statusLine(m, fresh, ctx)],
    plot: { draw: w => machineChart(opt, w, ctx), ...ctx.pointer({ view, points: load?.points, yields: m.yields, moves: true }) },
    facts: numbers(m),
  });
}

function ciLane(ci, view, ctx) {
  const last = ci?.last, passed = last?.conclusion === 'success';
  const opt = { view, now: ctx.now, load: null, bars: withWords((ci?.running || []).map(r => runBar(r, ctx.now)), ctx.now), memory: ctx.memory('GitHub CI'), axis: ctx.small, maxRows: 8, label: 'Runs on GitHub', more: 'https://github.com/LonghornRacingElectric/lhre/actions',
    empty: isPast(view, ctx.now) ? 'GitHub has the runs from before.' : null };
  return lane('GitHub CI', {
    who: [h('div', null, h('h2', null, 'GitHub CI'), h('small', null, 'Hosted runners')),
      h('div', { class: 'status' }, icon(ci ? (ci.running.length ? 'running' : 'open') : 'unknown'), h('span', null, ci ? (ci.running.length ? `${ci.running.length} running, ${ci.waiting ?? 'unknown'} waiting` : 'Nothing runs') : 'unknown'))],
    plot: { draw: w => machineChart(opt, w, ctx), ...ctx.pointer({ view, moves: true }) },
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

/** `view` is the time of the axis, and `tiles` are the loaded pieces of time. All else is the present. */
export function nowPage({ now: data, view, tiles }, ctx) {
  const gone = m => m.online === false && m.collector === 'none', known = around(tiles, view, data.jobs), past = isPast(view, ctx.now);
  // The computer that everybody can claim comes first, because most members of the team look for it only.
  const rank = m => m.yields ? 0 : m.threads && m.collector !== 'none' ? 1 : 2, machines = data.machines.filter(m => !gone(m)).toSorted((a, b) => rank(a) - rank(b)), away = data.machines.filter(gone);
  const list = sortJobs(data.jobs.filter(active), null, ctx.now), more = data.machines.map(moreJobs).filter(Boolean), nowHead = past && h('span', { class: 'now-head' }, 'Now');
  return [
    h('div', { class: 'top' }, h('h1', null, 'What is running'), ctx.age),
    !ctx.small && attention(data.attention, data.jobs, ctx),
    !data.machines.length && h('p', { class: 'empty' }, 'No machine has sent data yet.'),
    h('div', { class: 'board' },
      h('div', { class: 'axis-head', key: 'head' }, axisTools(view, { path: '/', usual: USUAL }, ctx),
        !ctx.small && h('div', { class: 'axis', 'aria-hidden': 'true' }, h('div', null, nowHead), h('div', { class: 'plot', draw: w => h('svg', { width: w, height: 24 * ctx.scale }, axisLabels({ from: view.from, to: view.to, now: ctx.now }, w, ctx)), ...ctx.pointer({ view, moves: true }) }), h('div', null, nowHead))),
      machines.map(m => machineLane(m, data.jobs, known, view, ctx)),
      ciLane(data.ci, view, ctx),
      away.length > 0 && offline(away, ctx)),
    // On a phone, the machines come first.
    ctx.small && attention(data.attention, data.jobs, ctx),
    known.more > 0 && h('p', { class: 'more-jobs', key: 'short' }, h('a', { href: `/jobs${viewQuery({ from: view.from, to: view.to })}` }, `${plural(known.more, 'shorter job')} of this time`)),
    machines.some(m => m.spark) && h('div', { class: 'key-row' }, h('ul', { class: 'key' }, h('li', null, h('i', { class: 'sw cell' }), 'One small cell is one CPU thread')), legend('filed', 'ci', 'unfiled', machines.some(m => m.yields) && 'people', 'system', 'none', 'next', data.jobs.some(j => j.needs.exclusive) && 'alone')),
    h('section', null, h('h2', { class: 'gap-top' }, 'Running and waiting'),
      list.length ? jobTable(list, ctx, { label: 'Running and waiting jobs' }) : !more.length && h('p', { class: 'empty' }, 'No job runs or waits.'), more),
  ];
}
