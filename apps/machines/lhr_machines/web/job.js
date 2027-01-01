// The page of one job: how it goes, its runs, its log, and everything in its record.

import { h } from './dom.js';
import {
  active, between, bytes, clock, cpuTime, duration, endText, exact, fit, jobPoints, lastAction, logMore, notesOf, outcome, placeRuns, plural, runTime, sentence,
  shellCommands, shortNames, stack, threads, ticks, when,
} from './logic.js';
import { axisLabels } from './chart.js';
import { icon, jobPath, machinePath, progress, state, tags } from './parts.js';

const REPO = 'https://github.com/LonghornRacingElectric/lhre/issues/';
const joined = (items, by) => items.flatMap((x, i) => i ? [by, x] : [x]);

/** What happened or will happen, in sentences. */
function story(job, ctx) {
  const { now } = ctx, end = endText(job, now), act = lastAction(job), lines = [];
  if (job.state === 'queued') lines.push(['Waits: ', h('b', null, job.reason || 'reason unknown'), `. Filed ${when(job.filed_at, now)}.`]);
  else if (active(job)) lines.push([job.started_at == null ? 'Started at an unknown time.' : `Started ${when(job.started_at, now)}, ${duration(now - job.started_at)} ago.`]);
  else if (job.started_at != null) lines.push([`Ran ${when(job.started_at, now)} to ${when(job.ended_at, now)}, ${duration(runTime(job, now))}.`]);
  else if (job.state === 'unknown') lines.push(['The state of this job is unknown.']);
  else lines.push([`Ended ${job.ended_at == null ? 'at an unknown time' : when(job.ended_at, now)}${job.state === 'stopped' ? ', before it started' : ''}.`]);
  if (end.late) lines.push([icon('look'), 'Should have ended ', h('b', null, end.text), `, ${duration(now - job.end.high)} ago.`]);
  else if (active(job)) lines.push([job.end.kind === 'indefinite' ? 'Has ' : end.text === 'unknown' ? 'End ' : job.end.kind === 'estimate' ? 'Ends between ' : 'Ends ',
    h('b', null, job.end.kind === 'estimate' ? end.text.replace(' to ', ' and ') : end.text), end.note && `, ${end.note}`, '.']);
  if (act) lines.push([h('b', null, `${job.state === 'paused' ? 'Paused' : 'Stopped'} by ${act.person}`), ` at ${when(act.at, now)}: ${act.reason}`]);
  else if (job.reason && !active(job)) lines.push([h('b', null, sentence(job.reason)), '.']);
  for (const n of notesOf(job)) if (n.key !== 'past_end' && (n.text || !n.look)) lines.push([n.look && icon('look'), n.text || `${sentence(n.word)}.`]);
  if (job.result) lines.push(['Result: ', h('b', null, job.result)]);
  return h('div', { class: 'story' }, lines.map(l => h('p', null, l)));
}

// How a run or a step looks. Each other result is a failure.
const LOOKS = { passed: ['done', 'finished'], ended: ['done', 'finished'], running: ['run', 'running'], 'cut off': ['hold', 'stopped'] };
const result = what => h('span', { class: 'st' }, icon(LOOKS[what]?.[1] || 'failed'), what);

function runsChart(placed, words, job, span, width, ctx) {
  const k = ctx.scale, { runs, places } = placed, room = Math.max(5, Math.min(22, 480 / places)) * k, top = 24 * k, gap = room > 10 * k ? 4 * k : 1;
  const x = t => (t - span.from) / (span.to - span.from) * width, height = top + places * room + 2, names = runs.map(r => words.get(r.item));
  return h('svg', { width, height, viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': `The runs of ${job.id} over time. The table below has the same values.` },
    h('path', { class: 'grid', d: ticks(span.from, span.to, width, 72 * k).map(t => `M${Math.round(x(t.t)) + 0.5} ${20 * k}V${height}`).join('') }),
    runs.map((r, i) => {
      const what = outcome(r.item, job.units.items, active(job)), look = LOOKS[what]?.[0] || 'bad', a = x(r.from), w = Math.max(1.5, x(r.to) - a - (x(r.to) - a > 6 ? 2 : 0.5)), y = top + r.place * room;
      const tall = room - gap, mark = look === 'bad' && w > 12 * k && room > 16 * k, cut = room > 16 * k ? fit(names[i], w - 9 * k - (mark ? 13 * k : 0), ctx.measure) : '';
      // Three letters of a name help nobody.
      const label = cut === names[i] || cut.length > 6 ? cut : '', left = label ? a + 5 * k : a + w / 2 - 3.5 * k;
      // The name of a run that just started stands behind it, because nothing comes after it.
      const behind = room > 16 * k && what === 'running' && label !== names[i] ? fit(names[i], width - a - w - 8 * k, ctx.measure) : '';
      return h('g', { key: `${r.item.name} ${r.from}`, 'data-tip': `${r.item.name}, ${what}, ${duration(r.to - r.from)} from ${clock(r.from)}` },
        h('rect', { class: look === 'bad' ? 'f-bad' : `b-${look} o-${look}`, x: a, y, width: w, height: tall }),
        mark && h('path', { class: 'cross', d: `M${left} ${y + 5.5 * k}l${7 * k} ${7 * k}m0 ${-7 * k}l${-7 * k} ${7 * k}` }),
        behind.length > label.length ? h('text', { class: 't', x: a + w + 6 * k, y: y + 13.5 * k }, behind)
          : label && h('text', { class: `t on-${look}`, x: a + (mark ? 18 : 5) * k, y: y + 13.5 * k }, label));
    }),
    active(job) && h('path', { class: 'now', d: `M${x(ctx.now)} ${16 * k}V${height}` }),
    axisLabels({ ...span, now: active(job) ? ctx.now : Infinity }, width, ctx));
}

function runs(job, ctx) {
  const u = job.units;
  if (!u?.items.length) return null;
  const placed = placeRuns(u.items, job.ended_at ?? ctx.now), done = u.done ?? 'unknown', drawable = placed.runs.length > 0;
  const first = Math.min(...placed.runs.map(r => r.from)), last = Math.max(...placed.runs.map(r => r.to), active(job) ? ctx.now : 0);
  const pad = Math.max(1, last - first) * 0.01, span = { from: first - pad, to: last + (active(job) ? (last - first) * 0.18 + 60 : pad) };
  const failed = u.items.filter(i => i.exit_code), going = active(job) ? u.items.filter(i => i.started_at != null && i.ended_at == null).length : 0;
  const words = shortNames(u.items.map(i => i.name)), names = new Map(u.items.map((item, i) => [item, words[i]]));
  const left = between((u.done ?? 0) + going, u.total);
  return h('section', null, h('h2', null, placed.places > 1 ? `Runs, ${placed.places} at a time` : 'Runs'),
    drawable && h('div', { class: 'plot', draw: w => runsChart(placed, names, job, span, w, ctx), ...ctx.pointer({ tips: true }) }),
    h('p', { class: 'soft' }, [`${done} ended`, going > 0 && `${going} running`, left > 0 && `${left} not started`].filter(Boolean).join(', ') + '.'),
    failed.length > 0 && h('p', null, h('b', null, 'Failed: '), joined(failed.slice(0, 5).map(i => `${names.get(i)} (exit ${i.exit_code})`), ', '), failed.length > 5 && ` and ${failed.length - 5} more`, '.'),
    h('details', { ontoggle: e => ctx.toggle('runs', e.target.open) }, h('summary', null, `${plural(u.items.length, 'run')} as a table`), ctx.open.has('runs') &&
      h('div', { class: 'scroll tall', tabindex: '0' }, h('table', { class: 'small' }, h('thead', null, h('tr', null, ['Run', 'Result', 'Started', 'Time'].map(t => h('th', { scope: 'col' }, t)))),
        h('tbody', null, placed.runs.map(r => h('tr', { key: `${r.item.name} ${r.from}` }, h('th', { scope: 'row', class: 'n path' }, r.item.name),
          h('td', null, result(outcome(r.item, u.items, active(job)))),
          h('td', { class: 'n' }, when(r.from, ctx.now)), h('td', { class: 'n' }, duration(r.to - r.from)))))))));
}

function steps(job, ctx) {
  if (!job.steps.length) return null;
  return h('section', null, h('h2', null, 'Steps'), h('table', { class: 'steps' }, h('thead', { class: 'sr' }, h('tr', null, ['Step', 'Result', 'Started', 'Time'].map(t => h('th', { scope: 'col' }, t)))),
    h('tbody', null, job.steps.map(s => h('tr', { key: `${s.name} ${s.started_at}` }, h('th', { scope: 'row' }, s.name), h('td', null, result(outcome(s, job.steps, active(job)))),
        h('td', { class: 'n' }, when(s.started_at, ctx.now)), h('td', { class: 'n' }, duration(between(s.started_at, s.ended_at ?? job.ended_at ?? ctx.now))))))));
}

const PARTS = [['own', 'f-run', 'This job'], ['other', 'f-done', 'Other jobs and CI'], ['unfiled', 'a-unfiled', 'Unfiled work'], ['system', 'f-sys', 'System']];

function load(job, machine, ctx) {
  if (!job.load?.t.length) return null;
  const points = jobPoints(job.load, job.id), span = { from: job.load.from, to: job.load.to }, other = job.other_load;
  const total = machine?.threads ?? Math.max(1, ...points.map(p => p.busy || 0));
  const draw = width => {
    const k = ctx.scale, top = 24 * k, roof = top + 16 * k, floor = roof + 70 * k, x = t => (t - span.from) / (span.to - span.from) * width, y = v => floor - Math.min(v, total) / total * (floor - roof);
    const areas = stack(points, PARTS.map(p => p[0]), x, y);
    return h('svg', { width, height: floor + 2, viewBox: `0 0 ${width} ${floor + 2}`, role: 'img', 'aria-label': `CPU load of ${job.machine} while the job ran` },
      h('path', { class: 'grid', d: ticks(span.from, span.to, width, 72 * k).map(t => `M${Math.round(x(t.t)) + 0.5} ${20 * k}V${floor}`).join('') }),
      PARTS.map(([name, color]) => areas[name] && h('path', { class: color, d: areas[name] })),
      h('path', { class: 'limit', d: `M0 ${Math.round(roof) + 0.5}H${width}` }), h('path', { class: 'base', d: `M0 ${Math.round(floor) + 0.5}H${width}` }),
      h('text', { class: 'unit', x: width, y: roof - 5 * k, 'text-anchor': 'end' }, `${total} threads`), axisLabels({ ...span, now: Infinity }, width, ctx));
  };
  const values = p => h('dl', null, p.owners ? PARTS.map(([name, color, text]) => [h('dt', null, h('i', { class: `sw ${color}` }), text), h('dd', { class: 'n' }, exact(p.owners[name]))]) : 'No data');
  return h('section', null, h('h2', null, `Load of ${job.machine} during the job`),
    h('div', { class: 'plot', draw, ...ctx.pointer({ ...span, points, only: values }) }),
    h('ul', { class: 'key' }, PARTS.map(([, color, text]) => h('li', null, h('i', { class: `sw ${color}` }), text))),
    other && h('p', { class: 'soft' }, `Other work: ${threads(other.mean)} threads on average, ${threads(other.max)} at most`, other.jobs.length > 0 && [', from ', joined(other.jobs.map(id => h('a', { class: 'n', href: jobPath(id) }, id)), ', ')], '.'));
}

/** Add the new lines only, so that selected text stays. Follow the end if the reader is at the end. */
function showLog(el, text) {
  const old = el.textContent, more = old.length < 400000 ? logMore(old, text) : null, follow = !old || el.scrollTop + el.clientHeight >= el.scrollHeight - 30;
  if (more == null) el.textContent = text;
  else if (more) el.append(more);
  if (follow) el.scrollTop = el.scrollHeight;
}

const needs = n => [n.threads != null && plural(n.threads, 'thread'), n.memory != null && bytes(n.memory), n.gpu && 'GPU', n.exclusive && 'the machine alone', n.spare && 'only spare time'].filter(Boolean).join(', ') || 'unknown';
const WHAT = { stop: 'Stopped', pause: 'Paused', resume: 'Resumed', skip: 'Put first in the line', end: 'New end given', ask: 'Question' };

function record(job, machine, ctx) {
  const { now } = ctx, mono = text => h('span', { class: 'n' }, text ?? 'unknown'), login = job.login;
  const facts = [
    ['Person', job.person], (job.tool || job.agent) && ['Filed with', [job.tool, job.agent && `${job.agent} agent`].filter(Boolean).join(', ')],
    login && ['Login', [login.person, login.from, login.at != null && when(login.at, now), login.key && `key ${login.key}`].filter(Boolean).join(', ')],
    job.refs.length > 0 && ['Issue', joined(job.refs.map(r => /^#\d+$/.test(r) ? h('a', { href: REPO + r.slice(1) }, r) : r), ' ')],
    ['Machine', [h('a', { href: machinePath(job.machine) }, job.machine), machine?.os && `, ${machine.os}`]],
    ['Filed', mono(when(job.filed_at, now))], between(job.filed_at, job.started_at) >= 60 && ['Waited', mono(duration(job.started_at - job.filed_at))],
    job.after.length > 0 && ['After', joined(job.after.map(id => h('a', { class: 'n', href: jobPath(id) }, id)), ', ')],
    ['Command', mono(job.command)], ['Folder', mono(job.folder)], ['Commit', mono(job.commit)], ['Image', mono(job.image)], ['Asked for', needs(job.needs)],
    job.started_at != null && ['Used', mono([cpuTime(job.used.cpu_seconds), job.used.memory_peak != null && `${bytes(job.used.memory_peak)} at most`, job.used.disk_written != null && `${bytes(job.used.disk_written)} written`].filter(Boolean).join(', '))],
    !active(job) && ['Exit code', mono(job.exit_code)], ['Output', mono(job.out && `${job.machine}:${job.out}`)],
  ].filter(Boolean);
  return h('dl', { class: 'pairs' }, facts.map(([k, v]) => [h('dt', null, k), h('dd', null, v)]));
}

const shell = (job, ctx) => h('section', null, h('h2', null, 'From a shell'), h('ul', { class: 'shell' },
  shellCommands(job).map(c =>
    h('li', { key: c }, h('code', null, c), h('button', { class: 'plainbutton', 'aria-label': `Copy ${c}`, onclick: () => ctx.copy(c) }, ctx.copied === c ? 'Copied' : 'Copy')))));

export function jobPage({ job, now }, ctx) {
  const machine = now?.machines.find(m => m.name === job.machine);
  return [
    h('div', { class: 'top' }, h('span', { class: 'n soft' }, job.id), h('h1', { class: 'long' }, job.title), state(job), tags(job), ctx.age),
    h('div', { class: 'two job' },
      h('div', null,
        h('section', null, job.units && h('p', { class: 'count' }, progress(job), job.units.parallel && active(job) && h('span', { class: 'soft' }, `${job.units.parallel} at a time`)), story(job, ctx)),
        runs(job, ctx), steps(job, ctx), load(job, machine, ctx),
        job.started_at != null && h('section', null, h('h2', null, 'Log'), job.log_tail ? [h('pre', { class: 'log', tabindex: '0', 'aria-label': 'End of the log', own: true, after: el => showLog(el, job.log_tail) }), h('p', { class: 'soft' }, `The end of the log.${job.out ? ` All of it is in ${job.machine}:${job.out}.` : ''}`)] : h('p', { class: 'empty' }, active(job) ? 'No output yet.' : 'No output.'))),
      h('div', null, h('section', null, h('h2', { class: 'sr' }, 'Record'), record(job, machine, ctx)),
        job.actions.length > 0 && h('section', null, h('h2', null, 'Changes by people'), h('table', null, h('thead', { class: 'sr' }, h('tr', null, h('th', { scope: 'col' }, 'Time'), h('th', { scope: 'col' }, 'Change'))),
          h('tbody', null, job.actions.toReversed().map(a => h('tr', { key: `${a.at} ${a.what}` }, h('td', { class: 'n time' }, when(a.at, ctx.now)), h('td', { class: 'w' }, `${Object.hasOwn(WHAT, a.what) ? WHAT[a.what] : a.what} by ${a.person}`, h('small', null, a.reason))))))),
        shell(job, ctx))),
  ];
}
