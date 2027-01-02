// What stands on the time axis: each bar has the same parts in the same order, and one rule for less room.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import * as shape from './shape.js';
import * as B from './bars.js';

const data = name => JSON.parse(readFileSync(new URL(`../../testdata/${name}.json`, import.meta.url)));
const MIN = 60, HOUR = 3600, DAY = 86400, NOON = Date.parse('2026-12-28T18:00:00Z') / 1000;
const measure = text => text.length * 7;
const end = (kind, low, high, basis = null) => ({ kind, low, high, basis });
const job = over => shape.job({ id: 'hil-7', machine: 'hil', title: 'Oval sweep', person: 'Ada Park', state: 'running', filed_at: NOON - 2 * HOUR, started_at: NOON - HOUR, end: end('unknown', null, null), ...over });
const view = { from: NOON - 4 * HOUR, to: NOON + HOUR, now: NOON, width: 500, measure }; // 100 pixels for an hour
const bar = (over, start = null) => B.jobBar(job(over), NOON, start);
const layout = (bars, over) => B.layoutBars(bars, { ...view, ...over });
const label = (over, more, start) => { const { icon, pill, title, fact, side } = layout([bar(over, start)], more).bars[0].label; return [icon, pill, title, fact, side].map(x => x ?? null); };

test('a short length of time', () => {
  assert.deepEqual([4, 59.6, 26 * MIN, 59.9 * MIN, HOUR, 70 * MIN, 23.99 * HOUR, 2 * DAY + 3.5 * HOUR, 3 * DAY].map(B.brief), ['4 s', '1 min', '26 min', '59 min', '1 h', '1 h 10', '23 h 59', '2 d 3 h', '3 d']);
});

test('the initials of a person, of two people and of nobody', () => {
  assert.deepEqual(['Ada Park', 'ada', 'Maximiliana van der Featherstone', 'Dee Ito and Ada Park', '', null, 'unknown'].map(B.initials), ['AP', 'A', 'MF', 'DI AP', '?', '?', '?']);
});

test('the fact of a bar is always a time: what is left, or what it took', () => {
  const fact = (over, start) => bar(over, start).fact;
  assert.equal(fact({ end: end('declared', NOON + 26 * MIN, NOON + 26 * MIN) }), '26 min left');
  assert.equal(fact({ end: end('estimate', NOON + 20 * MIN, NOON + 40 * MIN) }), '30 min left');
  assert.equal(fact({ end: end('declared', NOON - 20 * MIN, NOON - 20 * MIN), notes: ['past_end'] }), '20 min over');
  assert.equal(fact({ end: end('indefinite', null, NOON + DAY) }), 'no end');
  assert.equal(fact({}), '1 h so far');
  assert.equal(fact({ state: 'finished', started_at: NOON - 3 * HOUR, ended_at: NOON - 110 * MIN }), 'took 1 h 10');
  assert.equal(fact({ state: 'stopped', started_at: null, ended_at: NOON }), null);
  assert.equal(fact({ state: 'queued', started_at: null }), 'waits 2 h');
  assert.equal(fact({ state: 'queued', started_at: null }, NOON + 15 * MIN), 'starts in 15 min');
  assert.equal(fact({ state: 'paused', actions: [{ at: NOON - 5 * MIN, what: 'pause', person: 'Ada Park', reason: 'demo' }] }), 'paused 5 min');
});

test('the parts of a bar', () => {
  const parts = (over, start) => { const s = B.segments(job(over), NOON, start); return { ...s, parts: s.parts.map(p => [(p.from - NOON) / MIN, (p.to - NOON) / MIN, p.look]) }; };
  assert.deepEqual(parts({ end: end('estimate', NOON + 600, NOON + 1200) }), { parts: [[-60, 0, 'run'], [0, 10, 'next'], [10, 20, 'next-late']] });
  // The early end is over, and the job still runs.
  assert.deepEqual(parts({ end: end('estimate', NOON - 600, NOON + 1200) }).parts, [[-60, 0, 'run'], [0, 20, 'next-late']]);
  assert.deepEqual(parts({ end: end('declared', NOON + HOUR, NOON + HOUR) }), { parts: [[-60, 0, 'run'], [0, 60, 'next']], cap: { at: NOON + HOUR, kind: 'declared' } });
  assert.deepEqual(parts({ notes: ['past_end'], end: end('declared', NOON - 1200, NOON - 1200) }).parts, [[-60, -20, 'run'], [-20, 0, 'late']]);
  assert.deepEqual(parts({ end: end('indefinite', null, NOON + DAY) }), { parts: [[-60, 0, 'run']], open: true });
  assert.deepEqual(parts({ state: 'finished', ended_at: NOON - 1800 }).parts, [[-60, -30, 'done']]);
  const pause = (min, what = 'pause') => ({ at: NOON + min * MIN, what, person: 'Ada Park', reason: 'demo' });
  assert.deepEqual(parts({ state: 'paused', actions: [pause(-50), pause(-40, 'resume'), pause(-10)] }).parts, [[-60, -50, 'run'], [-50, -40, 'hold'], [-40, -10, 'run'], [-10, 0, 'hold']]);
  const queued = { state: 'queued', started_at: null, end: end('estimate', NOON + 4800, NOON + 6000) };
  assert.deepEqual(parts(queued, NOON + 1200).parts, [[20, 80, 'wait'], [80, 100, 'wait-late']]);
  assert.deepEqual(parts(queued, null), { parts: [], stub: NOON });
  assert.deepEqual(parts({ state: 'stopped', started_at: null, ended_at: NOON }).parts, []);
});

test('a waiting job starts after the jobs that it waits for, else when the machine is free', () => {
  const first = job({ id: 'hil-6', end: end('estimate', NOON + 600, NOON + 900) }), free = { low: NOON + 60 };
  assert.equal(B.startOf(job({ after: ['hil-6'] }), [first], free), NOON + 600);
  assert.equal(B.startOf(job({ after: ['hil-6'] }), [job({ id: 'hil-6' })], free), null);
  assert.equal(B.startOf(job({ after: ['hil-6'] }), [{ ...first, state: 'finished' }], free), NOON + 60);
  assert.equal(B.startOf(job(), [], { low: null }), null);
});

test('the icon says how it goes, and the fill says if it is over', () => {
  const look = over => { const b = bar(over); return [b.icon, b.edge]; };
  assert.deepEqual(look({}), ['running', null]);
  assert.deepEqual(look({ state: 'finished', ended_at: NOON }), ['finished', null]);
  assert.deepEqual(look({ state: 'finished', ended_at: NOON, units: { total: 20, done: 20, failed: 1, items: [] } }), ['look', 'look']);
  assert.deepEqual(look({ state: 'failed', ended_at: NOON }), ['failed', 'bad']);
  assert.deepEqual(look({ notes: ['stalled'] }), ['look', 'look']);
  assert.deepEqual(look({ notes: ['past_end'], end: end('declared', NOON - 60, NOON - 60) }), ['look', null]);
  assert.deepEqual(look({ state: 'constructor', ended_at: NOON }), ['unknown', null]);
});

test('with less room the fact goes, then the title is cut, then it goes, then the person. The icon stays', () => {
  const at = hours => label({ title: 'Oval sweep, twenty seeds', state: 'finished', started_at: NOON - hours * HOUR, ended_at: NOON - 1 }, { from: NOON - 4 * HOUR, to: NOON });
  const seen = [4, 2.75, 2.2, 1.6, 0.9, 0.5, 0.2].map(at).map(l => l.slice(0, 4).join(' | '));
  assert.deepEqual(seen, [
    'finished | Ada Park | Oval sweep, twenty seeds | took 3 h 59', 'finished | AP | Oval sweep, twenty seeds | took 2 h 44', 'finished | AP | Oval sweep, twenty seeds | ',
    'finished | AP | Oval sweep, twenty… | ', 'finished | AP | Oval s… | ', 'finished | AP |  | ', 'finished |  |  | ']);
  // Never a title without its person, and never a person without the icon.
  for (let h = 0.15; h < 4; h += 0.05) { const [icon, pill, title, fact] = at(h); assert.ok(icon && (pill || !title) && (title || !fact), `${h} h`); assert.ok(!title || title.length > 4, title); }
});

test('the label stands in its bar from the left end that one sees, or beside a bar that is too short', () => {
  const place = (over, more) => { const b = layout([bar(over)], more).bars[0]; return [b.label.side, b.label.x]; };
  assert.deepEqual(place({ started_at: NOON - 3 * HOUR }), ['in', 106]);
  // It started before the view and ends after it.
  assert.deepEqual(place({ started_at: NOON - 9 * HOUR, end: end('declared', NOON + DAY, NOON + DAY) }), ['in', 6]);
  assert.deepEqual(place({ started_at: NOON - 5 * MIN }, { to: NOON + 4 * HOUR }), ['right', 256]);
  // Half of a title on the bar is better than all of it beside the bar, but three letters are not.
  const long = { title: 'Oval sweep, twenty seeds', started_at: NOON - 130 * MIN };
  assert.deepEqual([place(long, { to: NOON + 4 * HOUR }), place(long, { to: NOON + 2 * HOUR })].map(p => p[0]), ['right', 'in']);
  // At the right edge of the view there is room on the left only.
  const late = layout([bar({ started_at: NOON - 5 * MIN })], { to: NOON + 6 * MIN }).bars[0];
  assert.equal(late.label.side, 'left');
  assert.ok(late.label.x > 300 && late.label.x + late.label.width <= late.x0 - 6);
  assert.deepEqual([late.label.icon, late.label.pill, late.label.title], ['running', 'AP', 'Oval sweep']);
});

test('the time stands at the right end, and never across two fills', () => {
  const at = over => layout([bar({ started_at: NOON - 3 * HOUR, ...over })]).bars[0].label.factAt;
  // 60 minutes are left: there is room behind the present. With 20 minutes there is none, so it stands before it.
  assert.equal(at({ end: end('declared', NOON + HOUR, NOON + HOUR) }), 400 + 100 - 6);
  assert.equal(at({ end: end('declared', NOON + 20 * MIN, NOON + 20 * MIN) }), 400 - 6);
});

test('one minute jobs beside a long one: an icon only where there is room, and no more rows for it', () => {
  const short = Array.from({ length: 30 }, (_, i) => bar({ id: `hil-${100 + i}`, state: 'finished', started_at: NOON - 3 * HOUR + i * 65, ended_at: NOON - 3 * HOUR + i * 65 + 60 }));
  const long = bar({ id: 'hil-1', started_at: NOON - 20 * HOUR }), { bars, rows } = layout([...short, long]);
  assert.equal(rows, 2);
  assert.equal(bars.length, 31);
  assert.equal(bars.filter(b => b.label).length, 2); // the long one, and the last of the short ones
  assert.equal(bars.find(b => b.key === 'hil-129').label.title, 'Oval sweep');
});

test('rows never overlap, with their labels too, and running jobs stay when rows are short', () => {
  const old = [1, 2, 3].map(i => bar({ id: `hil-${i}`, state: 'finished', started_at: NOON - 5 * HOUR + i * HOUR, ended_at: NOON - 4 * HOUR + i * HOUR }));
  const many = Array.from({ length: 40 }, (_, i) => bar({ id: `hil-${100 + i}`, state: i < 3 ? 'running' : 'queued', started_at: i < 3 ? NOON - HOUR : null }));
  const short = layout([...many.toReversed(), ...old], { maxRows: 5 });
  for (const key of ['hil-100', 'hil-101', 'hil-102']) assert.ok(short.bars.some(b => b.key === key), key);
  assert.equal(short.rows, 5);
  assert.ok(short.hidden >= 35);
  const spans = layout([...many, ...old]).bars.map(b => [b.row, Math.min(b.x0, b.label?.side === 'left' ? b.label.x : Infinity), Math.max(b.x1, b.label && b.label.side !== 'in' ? b.label.x + b.label.width : 0)]);
  for (const [i, a] of spans.entries()) for (const b of spans.slice(i + 1)) assert.ok(a[0] !== b[0] || a[2] <= b[1] || b[2] <= a[1], `${a} and ${b}`);
  for (const [, a, b] of spans) assert.ok(a >= -4 && b <= 504);
  // A waiting job would start where the label of a running one stands.
  assert.equal(layout([bar({ started_at: NOON - 5 * MIN }), bar({ id: 'hil-8', state: 'queued', started_at: null, end: end('declared', NOON + 3 * HOUR, NOON + 3 * HOUR) }, NOON + 30 * MIN)], { to: NOON + 4 * HOUR }).rows, 2);
});

test('a bar keeps its row while the axis moves, and when older jobs come in', () => {
  const past = (n, from, to) => bar({ id: `hil-${n}`, state: 'finished', started_at: NOON + from * HOUR, ended_at: NOON + to * HOUR });
  const few = [past(1, -3, -1), past(2, -2, -0.5), past(3, -1.5, 0)], more = [past(8, -9, -2.5), past(9, -9, -1.8), ...few], memory = {};
  const rows = (bars, over) => { const l = layout(bars, { memory, ...over }); return [Object.fromEntries(l.bars.map(b => [b.key, b.row])), l.rows]; };
  assert.deepEqual(rows(few), [{ 'hil-1': 0, 'hil-2': 1, 'hil-3': 2 }, 3]);
  // While the hand moves the axis, neither the rows nor their number change, also when jobs come in or go out of sight.
  const hour = { from: NOON - 0.9 * HOUR, to: NOON + 4.1 * HOUR, moving: true };
  assert.deepEqual(rows(few, hour), [{ 'hil-2': 1, 'hil-3': 2 }, 3]);
  const first = memory.rows, only = { from: NOON - 7.1 * HOUR, to: NOON - 2.1 * HOUR };
  assert.deepEqual(rows(few, { ...only, moving: true }), [{ 'hil-1': 0 }, 3]);
  assert.equal(memory.rows, first); // and no time goes into packing them again
  assert.deepEqual(rows(few, only), [{ 'hil-1': 0 }, 1]);
  rows(few);
  // What comes in takes free places, and moves nothing.
  assert.deepEqual(rows(more, { from: NOON - 5 * HOUR, to: NOON, moving: true }), [{ 'hil-1': 0, 'hil-2': 1, 'hil-3': 2, 'hil-8': 1, 'hil-9': 2 }, 3]);
  assert.deepEqual(rows(more, { from: NOON - 5 * HOUR, to: NOON }), [{ 'hil-1': 0, 'hil-2': 1, 'hil-3': 2, 'hil-8': 1, 'hil-9': 2 }, 3]);
  // Another scale is another picture, and the rows fill up from the top again.
  assert.deepEqual(rows(more, { from: NOON - 10 * HOUR, to: NOON }), [{ 'hil-8': 0, 'hil-9': 1, 'hil-1': 2, 'hil-2': 0, 'hil-3': 1 }, 3]);
});

test('a job out of sight gives its row to one that comes into sight', () => {
  const memory = {}, far = bar({ id: 'hil-1', state: 'finished', started_at: NOON + 1.5 * HOUR - 9 * DAY, ended_at: NOON + 2 * HOUR }), late = bar({ id: 'hil-2', state: 'finished', started_at: NOON - 9 * HOUR, ended_at: NOON - 2 * HOUR }), early = bar({ id: 'hil-3', state: 'finished', started_at: NOON - 20 * HOUR, ended_at: NOON - 8 * HOUR });
  layout([late], { memory, from: NOON - 7 * HOUR, to: NOON - 2.5 * HOUR });
  // The view is now before the start of the first one.
  const { bars, rows } = layout([late, early], { memory, from: NOON - 14 * HOUR, to: NOON - 9.5 * HOUR });
  assert.deepEqual([bars.map(b => [b.key, b.row]), rows, far.key], [[['hil-3', 0]], 1, 'hil-1']);
});

test('a tick alone beside a tiny bar says nothing, and a cross does', () => {
  const tiny = state => [0, 1].map(i => bar({ id: `hil-${i}`, state, started_at: NOON - 2 * HOUR + i * 25 * MIN, ended_at: NOON - 2 * HOUR + i * 25 * MIN + 30 }));
  const beside = state => layout(tiny(state)).bars[0].label;
  assert.equal(beside('finished'), null);
  assert.deepEqual([beside('failed').icon, beside('failed').pill], ['failed', null]);
});

test('the marks from before are bars too, and the last one ended when the present one began', () => {
  const mark = (state, from, over) => ({ ...shape.mark({ state, person: 'Ada Park', from_at: NOON + from * HOUR }), ...over });
  const bars = B.machineBars({ mark: mark('reserved', -1), marks: [mark('closed', -9, { ended_at: NOON - 8 * HOUR }), mark('open', -8), mark('exclusive', -3), mark('reserved', -1)], jobs: [], now: NOON });
  assert.deepEqual(bars.map(b => [b.icon, ...b.parts.map(p => [(p.from - NOON) / HOUR, (p.to - NOON) / HOUR]).flat()]), [['reserved', -1, Infinity], ['closed', -9, -8], ['exclusive', -3, -1]]);
});

test('a declared end has a mark until it is over', () => {
  const cap = min => layout([bar({ end: end('declared', NOON + min * MIN, NOON + min * MIN), notes: min < 0 ? ['past_end'] : [] })]).bars[0].cap;
  assert.deepEqual(cap(30), { x: 450, kind: 'declared' });
  assert.equal(cap(-30), null);
});

test('a claim, a closure and CI have the same parts as a job', () => {
  const parts = b => [b.icon, b.person, b.title, b.fact], mark = (over, yields = false) => parts(B.markBar({ ...shape.mark({ person: 'Ben Ortiz', from_at: NOON - HOUR, ...over }) }, NOON, yields));
  assert.deepEqual(mark({ state: 'exclusive', reason: 'detector timing', until_at: NOON + 2 * HOUR, until_kind: 'declared' }), ['exclusive', 'Ben Ortiz', 'Detector timing', '2 h left']);
  assert.deepEqual(mark({ state: 'reserved', reason: 'Personal robot project', until_kind: 'indefinite' }, true), ['reserved', 'Ben Ortiz', 'Personal robot project', 'no end']);
  // Words that the tool made itself say where the claim came from.
  assert.deepEqual(mark({ state: 'reserved', reason: 'claimed in Slack', via: 'slack', until_kind: 'unknown' }, true), ['reserved', 'Ben Ortiz', 'Claimed in #beam-machine', 'no end']);
  assert.deepEqual(mark({ state: 'closed', person: null }), ['closed', null, 'Closed', null]);
  assert.equal(B.markBar(shape.mark({ state: 'open' }), NOON), null);
  const run = B.runBar(shape.now(data('now')).ci.running[0], NOON + HOUR);
  assert.deepEqual(parts(run), ['running', B.CI, 'Repair the locks inside a Fast DDS port', run.fact]);
  assert.match(run.fact, / so far$/);
});

test('an exclusive job and its mark are one thing, so they are one bar', () => {
  const mark = shape.mark({ state: 'exclusive', person: 'Ada Park', from_at: NOON - HOUR, job: 'hil-7' });
  assert.deepEqual(B.machineBars({ mark, jobs: [job()], now: NOON }).map(b => b.key), ['hil-7']);
  assert.deepEqual(B.machineBars({ mark, jobs: [], now: NOON }).map(b => b.kind), ['mark']);
});

test('work that nobody filed becomes a bar, and an idle login does not', () => {
  const work = shape.machine({ ...data('machine'), work: data('work') }).work, loud = { ...work, groups: work.groups.map(g => ({ ...g, cpu: g.cpu + 5 })) };
  assert.deepEqual(B.workBars(work, NOON + HOUR), []);
  const [bar] = B.workBars(loud, NOON + HOUR);
  assert.deepEqual([bar.icon, bar.title, bar.parts[0].look, bar.href], ['look', '~/sweep', 'late', '#work']);
  const ci = B.workBars({ at: NOON, groups: [{ key: 'ci', owner: 'ci', title: 'CI runner', cpu: 4, started_at: NOON - MIN, login: null }] }, NOON);
  assert.deepEqual([ci[0].icon, ci[0].person, ci[0].parts[0].look], ['running', B.CI, 'run']);
});
