// The page of one machine: its load over time, the work on it, its disks and what happened.

import { h } from './dom.js';
import {
  between, busiest, bytes, bytesOf, cardText, clock, cpuTime, degrees, duration, exact, hottestText, markText, ownerAt, pastMarks, percent, pressureText, sentence, sparkPoints, temperatures, when,
} from './logic.js';
import { axisTools } from './axis.js';
import { machineBars } from './bars.js';
import { lineChart, loadOf, machineChart, seriesOf, withWords } from './chart.js';
import { claimBlock, statusLine } from './claim.js';
import { OWNER_WORDS, icon, jobPath, legend, look, machinePath, moreJobs, path, pill } from './parts.js';
import { weekLine } from './use.js';
import { around, joinPoints, viewQuery } from './view.js';

/** The time that the page shows without a time in its address. */
export const USUAL = '24h';

const specs = m => [m.os, [m.cpu, m.threads && `${m.threads} threads`, m.memory && bytes(m.memory), m.gpu].filter(Boolean).join(', ')].filter(Boolean).join('. ');

/** Field of a point, name, largest value, words for a value, and the value now. */
const SERIES = [
  ['memory', 'Memory', m => m.memory, bytes, m => bytesOf(m.sample?.memory.used, m.sample?.memory.total)],
  ['gpu', 'GPU', m => m.gpu && 100, percent, m => percent(busiest(m.sample)?.util)],
  ['temp', 'Hottest sensor', () => 100, degrees, m => m.sample ? hottestText(m.sample).text : 'unknown'],
];

/** The other values of a point, for the readout of the chart. */
const more = (p, series) => h('dl', null,
  p.jobs?.map(([id, v]) => [h('dt', { class: 'n' }, id), h('dd', { class: 'n' }, exact(v))]),
  series.map(([key, name, , text]) => [h('dt', null, name), h('dd', { class: 'n' }, text(p[key]))]));

function values(points, series, now, yields) {
  const heads = ['From', 'To', 'Threads', 'Filed', 'CI', OWNER_WORDS[ownerAt('unfiled', yields)], 'System', ...series.map(s => s[1])];
  return h('div', { class: 'scroll tall', tabindex: '0' }, h('table', { class: 'small' },
    h('thead', null, h('tr', null, heads.map((t, i) => h('th', { scope: 'col', class: i > 1 ? 'num' : null }, t)))),
    h('tbody', null, points.toReversed().map(p => h('tr', { key: p.from }, h('th', { scope: 'row', class: 'n' }, when(p.from, now)), h('td', { class: 'n' }, clock(p.to)),
      p.owners ? [exact(p.busy), ...['filed', 'ci', 'unfiled', 'system'].map(o => exact(p.owners[o]))].map(v => h('td', { class: 'n num' }, v)) : h('td', { colspan: '5' }, 'no data'),
      series.map(([key, , , text]) => h('td', { class: 'n num' }, text(p[key]))))))));
}

function charts(m, view, tiles, ctx) {
  const { jobs, parts } = around(tiles, view, m.jobs), history = pastMarks(m.marks).filter(p => !p.holds).map(p => ({ ...p.mark, ended_at: p.ended }));
  const joined = joinPoints(parts, piece => piece.points(), m.spark ? sparkPoints(m.spark, ctx.now) : [], ctx.now), load = loadOf(joined, m.threads), { points } = load;
  const series = SERIES.filter(([key, , max]) => max(m) && (!points.length || points.some(p => p[key] != null))).map(s => ({ s, made: seriesOf(points, p => p[s[0]], s[2](m)) }));
  const bars = withWords(machineBars({ mark: m.mark, marks: history, yields: m.yields, jobs, work: m.yields ? null : m.work, free: m.free, now: ctx.now }), ctx.now);
  const opt = {
    view, now: ctx.now, load, bars, yields: m.yields, unit: true, memory: ctx.memory(m.name), axis: true, loadHeight: ctx.small ? 120 : 190, maxRows: 24, label: `Jobs and CPU load of ${m.name}`,
    more: `/jobs?machine=${encodeURIComponent(m.name)}&${viewQuery({ from: view.from, to: view.to }).slice(1)}`,
  };
  return [
    axisTools(view, { path: machinePath(m.name), usual: USUAL }, ctx),
    h('div', { class: 'plots', ...ctx.pointer({ view, points, yields: m.yields, moves: true, more: p => more(p, series.map(x => x.s)) }) },
      h('div', { class: 'plot', draw: w => machineChart(opt, w, ctx) }),
      series.map(({ s: [key, name, max, text, last], made }) => h('div', { class: 'mini', key },
        h('p', null, h('span', null, name, h('span', { class: 'n soft' }, ` ${last(m)} now`)), h('span', { class: 'n soft' }, text(max(m)))),
        h('div', { class: 'plot', draw: w => lineChart({ view, now: ctx.now, series: made }, w, ctx) })))),
    legend('filed', 'ci', ownerAt('unfiled', m.yields), 'system', 'none'),
    h('details', { class: 'values', key: 'values', ontoggle: e => ctx.toggle('values', e.target.open) }, h('summary', null, 'Values as a table'),
      ctx.open.has('values') && values(points.filter(p => p.to > view.from && p.from < view.to), series.map(x => x.s), ctx.now, m.yields)),
  ];
}

/** Why no new job starts here, whatever the caps say. */
const CLOSED = {
  reserved: m => m.yields ? 'No job starts while somebody has it.' : `Only ${m.mark.person || 'the person who reserved it'} starts jobs now.`,
  exclusive: () => 'No other job starts while it is exclusive.', paused: () => 'No job starts while the queue is paused.', closed: () => 'No job starts while it is closed.',
};
const PRIORITY = nice => nice == null ? 'unknown' : nice >= 19 ? 'lowest' : nice > 0 ? 'low' : nice < 0 ? 'high' : 'normal';

function workTable(m, ctx) {
  const row = g => {
    const open = ctx.open.has(g.key), id = `work-${g.key}`, from = g.login && [g.login.from, g.login.at != null && `login ${when(g.login.at, ctx.now)}`, g.login.key && `key ${g.login.key}`].filter(Boolean).join(', ');
    const clues = [g.folder, g.container && [g.container.name, g.container.image].filter(Boolean).join(', '), from].filter(Boolean);
    return [
      h('tr', { key: g.key, class: open ? 'opened' : null },
        h('th', { scope: 'row', class: 'w' }, h('div', { class: g.processes.length ? 'work' : 'work single' },
          g.processes.length > 0 && h('button', { class: 'expand', 'aria-expanded': String(open), 'aria-label': `Processes of ${g.title}`, onclick: () => ctx.toggle(g.key, !open) }, h('svg', { viewBox: '0 0 10 10', 'aria-hidden': 'true' }, h('path', { class: 'chev', d: 'M3 1.5L6.5 5L3 8.5' }))),
          h('div', null, g.job ? [h('a', { class: 'n', href: jobPath(g.job) }, g.job), ' ', g.title] : g.title, open && clues.map(c => h('small', null, c))))),
        h('td', null, g.owner === 'unfiled' && !m.yields ? look('Unfiled') : g.owner === 'filed' ? g.login?.person || 'Filed' : h('span', { class: 'soft' }, OWNER_WORDS[ownerAt(g.owner, m.yields)] || 'unknown'),
          g.owner === 'unfiled' && g.login && h('small', null, `from ${[g.login.person, g.login.from].filter(Boolean).join(', ') || 'unknown'}`)),
        h('td', { class: 'n num' }, exact(g.cpu)), h('td', { class: 'n num' }, bytes(g.memory)),
        h('td', { class: 'n' }, when(g.started_at, ctx.now)), h('td', { class: 'n' }, cpuTime(g.cpu_seconds).replace('CPU ', '')), h('td', null, PRIORITY(g.nice))),
      open && g.processes.map(p => h('tr', { key: `${g.key} ${p.pid}`, class: 'process' },
        h('th', { scope: 'row', class: 'w n' }, h('div', { class: 'command' }, p.command)), h('td', { class: 'n' }, `${p.user} ${p.pid ?? 'unknown'}`),
        h('td', { class: 'n num' }, exact(p.cpu)), h('td', { class: 'n num' }, bytes(p.memory)), h('td', { class: 'n' }, when(p.started_at, ctx.now)), h('td'), h('td'))),
    ];
  };
  return h('section', { id: 'work' }, h('h2', null, 'Work now', m.work && h('span', { class: 'asof' }, `as of ${m.work.at == null ? 'unknown' : clock(m.work.at)}`)),
    !m.work ? h('p', { class: 'empty' }, 'unknown') : !m.work.groups.length ? h('p', { class: 'empty' }, 'Nothing runs.') : h('div', { class: 'scroll' }, h('table', { class: 'worklist' },
      h('thead', null, h('tr', null, [['Work'], ['Owner'], ['Threads', 'num'], ['Memory', 'num'], ['Started'], ['CPU time'], ['Priority']].map(([t, c]) => h('th', { scope: 'col', class: c }, t)))),
      h('tbody', null, m.work.groups.map(row)))));
}

const bar = (share, warn) => h('span', { class: 'bar', 'aria-hidden': 'true' }, h('i', { class: warn ? 'look' : null, style: { width: `${Math.min(100, share * 100)}%` } }));

function disks(m) {
  return [
    m.sample?.disks.length > 0 && h('section', null, h('h2', null, 'Disks'), h('div', { class: 'scroll' }, h('table', null,
      h('thead', { class: 'sr' }, h('tr', null, ['Disk', 'Used', 'Size', 'Free'].map(t => h('th', { scope: 'col' }, t)))),
      h('tbody', null, m.sample.disks.map(d => {
        const left = between(d.used, d.total), share = left == null ? null : d.used / d.total, full = share > 0.9;
        return h('tr', { key: d.mount }, h('th', { scope: 'row', class: 'n path' }, path(d.mount)), h('td', { class: 'share' }, bar(share, full), h('span', { class: 'n' }, percent(share && share * 100)), full && icon('look')),
          h('td', { class: 'n' }, bytesOf(d.used, d.total)), h('td', { class: 'n wide-only' }, `${left == null ? 'unknown' : bytes(Math.max(0, left))} free`));
      }))))),
    m.folders?.length > 0 && h('section', null, h('h2', null, 'Large folders'), h('table', null,
      h('thead', { class: 'sr' }, h('tr', null, ['Folder', 'Size', 'Person'].map(t => h('th', { scope: 'col' }, t)))),
      h('tbody', null, m.folders.map(f => h('tr', { key: f.path }, h('th', { scope: 'row', class: 'n path' }, path(f.path)), h('td', { class: 'n' }, bytes(f.used)), h('td', null, f.person)))))),
  ];
}

function conditions(m, ctx) {
  const s = m.sample, started = m.events.find(e => e.kind === 'boot'), caps = m.caps || {};
  const limits = [caps.max_threads && `at most ${caps.max_threads} threads`, caps.max_memory && `at most ${bytes(caps.max_memory)}`, caps.allow_exclusive === false && 'no exclusive jobs', caps.low_priority && 'low priority'].filter(Boolean);
  const facts = [
    s && ['Last data', s.at == null ? 'unknown' : `${duration(ctx.now - s.at)} ago`],
    // The temperature of a card stands at the card.
    s && temperatures(s).filter(x => x.name !== 'GPU' || !s.gpu.length).map(x => [`${x.name} temperature`, x.t == null ? x.why : degrees(x.t)]),
    s && ['Waiting for CPU', pressureText(s)],
    s?.cpu.load1 != null && ['Load average', exact(s.cpu.load1)],
    s?.gpu.map(g => { const { known, missing } = cardText(g, s); return [g.name || 'GPU', known || missing.length ? [known, missing.map(text => h('small', null, sentence(text)))] : 'unknown']; }),
    s?.power && [['Power', s.power.watts == null ? 'unknown' : `${exact(s.power.watts)} W`], ['Power mode', s.power.mode || 'unknown'], ['Clocks', s.power.clocks || 'unknown']],
    started && ['Up since', when(started.at, ctx.now)],
    m.version && ['Collector', m.version],
    m.online === false && ['Last seen', when(m.last_seen_at, ctx.now)],
  ].filter(Boolean).flatMap(f => typeof f[0] === 'string' ? [f] : f);
  return [
    facts.length > 0 && h('section', null, h('h2', null, 'Conditions'), h('dl', { class: 'pairs' }, facts.map(([k, v]) => [h('dt', null, k), h('dd', { class: 'n' }, v)]))),
    h('section', null, h('h2', null, 'Jobs here'), h('p', null, !m.takes_jobs ? 'Takes no jobs.' : CLOSED[m.mark.state] ? CLOSED[m.mark.state](m) : `Takes jobs ${[m.yields && 'only while nobody uses it', m.only_by_name && 'only if they name it', limits.length && `with ${limits.join(', ')}`].filter(Boolean).join(', ') || 'without a limit'}.`,
      m.yields && [' ', h('a', { href: '/how' }, 'How this works'), '.'],
      caps.ask && [' Add ', h('code', null, caps.ask), '.'], ' ', h('a', { href: `/jobs?machine=${encodeURIComponent(m.name)}` }, `All jobs on ${m.name}`))),
  ];
}

function history(m, ctx) {
  const marks = pastMarks(m.marks), say = k => markText(k, ctx.now, m.yields);
  const until = ({ mark, holds, ended, timedOut }) => holds ? say(mark).end || 'has it now' : `until ${when(ended, ctx.now)}${timedOut ? ', timed out without an answer' : ''}`;
  return [
    h('section', null, h('h2', null, 'Events'), m.events.length ? h('table', null, h('thead', { class: 'sr' }, h('tr', null, h('th', { scope: 'col' }, 'Time'), h('th', { scope: 'col' }, 'Event'))),
      h('tbody', null, m.events.map(e => h('tr', { key: `${e.at} ${e.text}` }, h('td', { class: 'n time' }, when(e.at, ctx.now)), h('td', { class: 'w' }, e.text))))) : h('p', { class: 'empty' }, 'No events.')),
    marks.length > 0 && h('section', null, h('h2', null, m.yields ? 'Who had it' : 'Reservations and closures'), h('table', null, h('thead', { class: 'sr' }, h('tr', null, ['From', 'Who', 'What for, and until when'].map(t => h('th', { scope: 'col' }, t)))),
      h('tbody', null, marks.map(past => h('tr', { key: `${past.mark.from_at} ${past.mark.state}` }, h('td', { class: 'n time' }, when(past.mark.from_at, ctx.now)),
        h('td', null, h('span', { class: 'st' }, icon(past.mark.state), h('span', { class: 'sr' }, say(past.mark).word), pill(past.mark.person))),
        h('td', { class: 'w' }, sentence(say(past.mark).why || say(past.mark).word), h('small', null, until(past)))))))),
  ];
}

/** `view` is the time of the axis, and `tiles` are the loaded pieces of time. All else is the present. */
export function machinePage({ machine: m, view, tiles }, ctx) {
  const mark = markText(m.mark, ctx.now, m.yields), held = !['open', 'unknown'].includes(m.mark.state);
  return [
    h('div', { class: 'top' }, h('h1', null, m.name), statusLine(m, m.jobs, ctx, false), h('span', { class: 'soft' }, [m.role, specs(m)].filter(Boolean).join('. ')), ctx.age),
    weekLine(m, ctx.now),
    m.yields ? claimBlock(m, m.jobs, ctx) : held && h('p', { class: 'why' }, m.mark.reason && h('span', null, sentence(m.mark.reason)), m.mark.job && h('a', { class: 'n', href: jobPath(m.mark.job) }, m.mark.job), h('span', { class: 'soft' }, mark.since)),
    m.threads && m.collector !== 'none' ? charts(m, view, tiles, ctx) : h('p', { class: 'empty' }, m.collector === 'none' ? 'Nobody measures the load of this machine.' : 'The load of this machine is unknown.'),
    moreJobs(m),
    h('div', { class: 'two' }, h('div', null, m.collector !== 'none' && workTable(m, ctx), history(m, ctx)), h('div', null, disks(m), conditions(m, ctx))),
  ];
}
