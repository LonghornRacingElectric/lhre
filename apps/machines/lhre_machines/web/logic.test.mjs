// node --test lhre_machines/web/*.test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import * as L from './logic.js';
import { segments } from './bars.js';

const data = name => JSON.parse(readFileSync(new URL(`../../testdata/${name}.json`, import.meta.url)));
// Austin is 6 hours behind UTC in winter and 5 in summer.
const at = text => Date.parse(text) / 1000;
const NOON = at('2026-12-28T12:00:00-06:00'), MIN = 60, HOUR = 3600, DAY = 86400;
const words = text => text.replaceAll('\u00a0', ' ');
const job = (over = {}) => ({
  ...data('job'), id: 'hil-7', title: 'Oval sweep', state: 'running', started_at: NOON - HOUR, filed_at: NOON - 2 * HOUR, ended_at: null, after: [], notes: [], actions: [],
  units: null, reason: null, end: { kind: 'unknown', low: null, high: null, basis: null }, ...over,
});
const end = (kind, low, high, basis = null) => ({ kind, low, high, basis });
const measure = text => text.length * 7;

test('times are Austin times, in winter and in summer', () => {
  assert.equal(words(L.clock(at('2026-12-28T18:44:00Z'))), '12:44 PM');
  assert.equal(words(L.clock(at('2026-07-04T17:05:00Z'))), '12:05 PM');
  assert.equal(words(L.clock(at('2026-12-28T06:00:00Z'))), '12:00 AM');
});

test('a moment says no more than the reader needs', () => {
  assert.equal(words(L.when(NOON - 11 * HOUR, NOON)), '1:00 AM');
  assert.equal(words(L.when(NOON - 13 * HOUR, NOON)), 'Dec 27, 11:00 PM');
  assert.equal(words(L.when(at('2026-12-04T09:00:00-06:00'), NOON)), 'Dec 4');
  assert.equal(words(L.when(at('2026-02-04T09:00:00-06:00'), NOON)), 'Feb 4, 2026');
  assert.equal(words(L.chosen(at('2027-01-04T18:00:00-06:00'), NOON)), 'Jan 4, 6 PM');
  assert.equal(L.when(null, NOON), 'unknown');
});

test('a range names the half of the day and the day once', () => {
  const r = (a, b) => words(L.range(at(a), at(b), NOON));
  assert.equal(r('2026-12-28T12:59:00-06:00', '2026-12-28T13:18:00-06:00'), '12:59 to 1:18 PM');
  assert.equal(r('2026-12-28T11:40:00-06:00', '2026-12-28T13:18:00-06:00'), '11:40 AM to 1:18 PM');
  assert.equal(r('2026-12-28T23:40:00-06:00', '2026-12-29T01:10:00-06:00'), '11:40 PM to Dec 29, 1:10 AM');
  assert.equal(r('2026-12-30T08:10:00-06:00', '2026-12-30T09:20:00-06:00'), 'Dec 30, 8:10 to 9:20 AM');
  assert.equal(r('2026-12-28T13:34:00-06:00', '2026-12-28T13:34:00-06:00'), '1:34 PM');
});

test('durations and amounts', () => {
  assert.deepEqual([45, 90, 600, 1620, 7620, 100 * HOUR, null].map(L.duration), ['45 s', '1 min 30 s', '10 min', '27 min', '2 h 07 min', '4 days 4 h', 'unknown']);
  assert.deepEqual([34, 4, 4.9, 1.8 * 1024, 0.9, 0].map(gb => L.bytes(gb * 2 ** 30)), ['34 GB', '4 GB', '4.9 GB', '1.8 TB', '922 MB', '0 B']);
  assert.equal(L.bytes(null), 'unknown');
  assert.equal(L.bytesOf(null, 60e9), 'unknown');
  assert.deepEqual([39.5, 9.96, 0.1, null].map(L.threads), ['40', '10', '0.1', 'unknown']);
  assert.equal(L.percent(null), 'unknown');
});

test('a field of the address keeps its time through both changes of the clock', () => {
  for (const t of ['2026-12-28T06:12:00-06:00', '2026-07-01T23:59:00-05:00', '2027-03-14T03:30:00-05:00', '2026-11-01T03:00:00-06:00']) assert.equal(L.fromField(L.toField(at(t))), at(t));
  assert.equal(L.toField(at('2026-12-28T12:12:00Z')), '2026-12-28T06:12');
  for (const bad of ['', null, 'yesterday', '2026-12-28', '2026-12-28T06:12:00']) assert.equal(L.fromField(bad), null);
});

test('the end of a job, in the words of each kind', () => {
  const say = (e, over) => { const { text, note, late } = L.endText(job({ end: e, ...over }), NOON); return [words(text), note && words(note), late]; };
  const jan4 = at('2027-01-04T18:00:00-06:00');
  assert.deepEqual(say(end('declared', jan4, jan4)), ['Jan 4, 6 PM', 'set by the owner', false]);
  assert.deepEqual(say(end('approximate', jan4, jan4)), ['about Jan 4', 'set by the owner', false]);
  assert.deepEqual(say(end('approximate', NOON + 6 * HOUR, NOON + 6 * HOUR)), ['about 6 PM', 'set by the owner', false]);
  assert.deepEqual(say(end('indefinite', null, NOON + 10 * DAY, 'the game server')), ['no end', 'asked again Jan 7, the game server', false]);
  assert.deepEqual(say(end('estimate', NOON + 59 * MIN, NOON + 78 * MIN, '8 of 20 runs')), ['12:59 to 1:18 PM', 'from 8 of 20 runs', false]);
  assert.deepEqual(say(end('estimate', NOON - 90 * MIN, NOON - 60 * MIN)), ['10:30 to 11:00 AM', null, true]);
  assert.deepEqual(say(end('declared', NOON - 90 * MIN, NOON - 90 * MIN)), ['10:30 AM', '1 h 30 min ago, still running', true]);
  assert.deepEqual(say(end('unknown', null, null)), ['unknown', null, false]);
  assert.deepEqual(say(end('declared', jan4, jan4), { state: 'finished', ended_at: NOON - HOUR }), ['11:00 AM', null, false]);
});

test('a stopped job says who stopped it and why, and a queued job why it waits', () => {
  const actions = [{ at: 1, what: 'stop', person: 'Ada Park', reason: 'wrong branch' }, { at: 2, what: 'end', person: 'Ben Ortiz', reason: 'later' }];
  assert.equal(L.reasonOf(job({ state: 'stopped', ended_at: NOON, actions, reason: 'stopped' })), 'by Ada Park: wrong branch');
  assert.equal(L.reasonOf(job({ state: 'queued', started_at: null, reason: 'after hil-6' })), 'after hil-6');
  // An old pause does not explain a job that runs again.
  assert.equal(L.reasonOf(job({ actions: [{ at: 1, what: 'pause', person: 'Ada Park', reason: 'demo' }] })), null);
});

test('the mark of a machine', () => {
  const mark = over => { const m = L.markText({ state: 'exclusive', from_at: NOON - 3 * DAY, until_at: null, until_kind: null, ...over }, NOON); return [m.word, words(m.since), words(m.end)]; };
  assert.deepEqual(mark({ until_kind: 'indefinite' }), ['Exclusive', 'since Dec 25, 12:00 PM', 'no end given']);
  assert.deepEqual(mark({ until_at: NOON + 6 * HOUR, until_kind: 'approximate' }), ['Exclusive', 'since Dec 25, 12:00 PM', 'until about 6 PM']);
  assert.deepEqual(mark({}), ['Exclusive', 'since Dec 25, 12:00 PM', 'end unknown']);
});

test('the status line says if one may use a machine, and until when', () => {
  const none = { needs: {}, end: end('unknown', null, null) }, hil = over => ({ name: 'hil', threads: 48, online: true, collector: 'ok', yields: false, sample: { at: NOON - 2 * HOUR }, mark: { state: 'open', person: null, until_at: null, until_kind: null }, ...over });
  const say = (over, jobs = []) => { const s = L.statusOf(hil(over), jobs, NOON); return words([s.icon, s.words, s.until].filter(Boolean).join(' | ')).replace(' | ,', ','); };
  const mark = over => ({ mark: { state: 'reserved', person: 'Dee Ito', until_at: null, until_kind: null, ...over } });
  assert.equal(say({}), 'open | Free now');
  assert.equal(say({ ...mark({ until_kind: 'unknown' }), yields: true }), 'reserved | Claimed, no end');
  assert.equal(say(mark({ until_at: NOON + 6 * HOUR })), 'reserved | Reserved | until 6 PM');
  assert.equal(say(mark({ state: 'exclusive', until_at: NOON + 2 * HOUR, until_kind: 'approximate' })), 'exclusive | Exclusive | until about 2 PM');
  assert.equal(say(mark({ state: 'closed', until_at: NOON + 21 * HOUR })), 'closed | Closed | until Tue 9 AM');
  assert.equal(say(mark({ state: 'paused', until_kind: 'indefinite' })), 'paused | Queue paused, no end');
  assert.equal(say({ online: false, last_seen_at: NOON - 20 * DAY }), 'off | Offline since Dec 8');
  assert.equal(say({ collector: 'silent' }), 'look | No data since 10 AM');
  // The telemetry server takes a job only when no other machine can.
  assert.equal(say({ caps: { ask: '--production' } }), 'open | Free now, but use it last');
  // A mark of a person says more than a missing number.
  assert.equal(say({ collector: 'silent', ...mark({}) }), 'reserved | Reserved, end unknown');
  // A job of a normal size asks for a quarter of the machine.
  const run = (threads, min, over) => job({ needs: { threads }, end: end('declared', NOON + min * MIN, NOON + min * MIN), ...over });
  assert.equal(say({}, [run(36, 60)]), 'open | Free now');
  assert.equal(say({}, [run(30, 20), run(14, 62)]), 'queued | Free | about 12:20 PM');
  assert.equal(say({}, [run(6, 20), run(42, 62)]), 'queued | Free | about 1 PM');
  assert.equal(say({}, [run(48, 62, { end: none.end })]), 'queued | Full, end unknown');
  assert.equal(say({}, [run(48, -10)]), 'queued | Full, end unknown');
  assert.equal(say({}, [run(48, 62, { needs: { threads: 48, spare: true } })]), 'open | Free now');
  assert.equal(say({}, [run(4, 62), run(4, 130, { state: 'queued' })]), 'queued | Free | about 2:15 PM');
  assert.equal(say({}, [run(4, 62), run(4, 130, { state: 'queued', ...none })]), 'queued | Full, 1 job waits');
  assert.equal(say({ more: 5 }, [run(4, 62)]), 'queued | Full, 5 jobs wait');
});

test('a computer that people sit at: who has it, and what the reader can do', () => {
  const beam = (mark, unfiled = 0) => ({ collector: 'ok', sample: { cpu: { by_owner: { filed: 0, ci: 0, unfiled, system: 1 } } }, free: {}, mark: { state: 'reserved', person: 'Dee Ito', reason: 'claimed', from_at: NOON - HOUR, until_at: null, until_kind: null, via: 'slack', ...mark } });
  const say = (m, person = 'Ada Park', jobs = 0) => { const { who, text, action } = L.holding(m, person ? ['ada', person] : [], jobs, NOON); return [words(who + text), action]; };
  assert.deepEqual(say(beam()), ['Dee Ito has it since 11:00 AM, claimed in #beam-machine.', null]);
  assert.deepEqual(say(beam(), 'Dee Ito'), ['You have it since 11:00 AM, claimed in #beam-machine.', 'release']);
  // Two people can claim it together, and each of them can end that.
  assert.deepEqual(say(beam({ person: 'Dee Ito and Ada Park' })), ['Dee Ito and Ada Park have it since 11:00 AM, claimed in #beam-machine.', 'release']);
  assert.deepEqual(say(beam({ person: 'Dee Ito and Ada Park' }), 'Ben Ortiz'), ['Dee Ito and Ada Park have it since 11:00 AM, claimed in #beam-machine.', null]);
  // A reader without a name must not get the button of a claim without a name.
  assert.deepEqual(say(beam({ person: null, via: 'computer' }), null), ['Somebody has it since 11:00 AM, claimed at the computer.', null]);
  assert.deepEqual(say(beam({ until_at: NOON + DAY, until_kind: 'declared', via: 'site' })), ['Dee Ito has it since 11:00 AM, claimed on this site, until Dec 29, 12 PM.', null]);
  const open = { state: 'open', person: null, reason: null, via: 'slack' };
  assert.deepEqual(say(beam(open)), ['Nobody has claimed it.', 'claim']);
  assert.deepEqual(say(beam(open), null, 1), ['Nobody has claimed it. 1 team job runs on it.', 'claim']);
  assert.deepEqual(say(beam(open), null, 2), ['Nobody has claimed it. 2 team jobs run on it.', 'claim']);
  assert.deepEqual(say(beam(open, 4.1)), ['Nobody has claimed it, but programs of people run on it.', 'claim']);
  assert.deepEqual(say(beam(open, 4)), ['Nobody has claimed it.', 'claim']);
  // Nobody said "off". The page must not make it look like that.
  assert.deepEqual(say(beam({ ...open, via: 'timeout' })), ['Nobody has claimed it. The last claim timed out at 11:00 AM.', 'claim']);
  assert.deepEqual(say(beam({ ...open, via: 'timeout', person: 'Dee Ito' })), ['Nobody has claimed it. The claim of Dee Ito timed out at 11:00 AM.', 'claim']);
  assert.deepEqual(say(beam({ state: 'closed', reason: 'new disk' })), ['Nobody may use it now. Dee Ito: new disk, end unknown.', null]);
  assert.deepEqual(say(beam({ state: 'exclusive', reason: 'timing' })), ['Nobody may use it now. Dee Ito: timing, end unknown.', null]);
  assert.deepEqual(say(beam({ state: 'exclusive', job: 'beam-machine-4' })), ['Nobody has claimed it.', 'claim']);
});

test('the names of the reader', () => {
  assert.deepEqual(L.namesOf({ email: 'ada@example.org', person: 'Ada Park', names: ['Ada Park', 'Ada P'] }), ['Ada Park', 'Ada P']);
  assert.deepEqual(L.namesOf({ email: 'ada@example.org', person: 'Ada Park' }), ['Ada Park']);
  assert.deepEqual(L.namesOf({ email: 'ada@example.org', person: null }), ['ada']);
  assert.deepEqual(L.namesOf(undefined), []);
});

test('the end of each claim is when the next mark began', () => {
  const mark = (state, person, from_at, via) => ({ state, person, from_at, via });
  const past = L.pastMarks([mark('reserved', 'C', 50, 'site'), mark('open', null, 40, 'timeout'), mark('reserved', 'B', 30, 'computer'), mark('reserved', 'A', 10, 'slack')]);
  assert.deepEqual(past.map(p => [p.mark.person, p.ended, p.timedOut]), [['C', null, false], ['B', 40, true], ['A', 30, false]]);
});

test('what the reader did a moment ago holds until the server says something newer', () => {
  const at = (from_at, person) => ({ from_at, person });
  assert.equal(L.newerMark(at(10, 'server'), at(20, 'own')).person, 'own');
  assert.equal(L.newerMark(at(20, 'server'), at(20, 'own')).person, 'server');
  assert.equal(L.newerMark(at(30, 'server'), at(20, 'own')).person, 'server');
  assert.equal(L.newerMark(at(null, 'server'), at(20, 'own')).person, 'own');
  assert.equal(L.newerMark(at(10, 'server'), undefined).person, 'server');
});

test('the thread cells add up to the number beside them', () => {
  const count = cells => ['filed', 'ci', 'unfiled', 'system', ''].map(o => cells.filter(c => c === o).length);
  assert.deepEqual(count(L.threadCells(48, { filed: 38.9, ci: 0, unfiled: 0, system: 0.6 })), [39, 0, 0, 1, 8]);
  assert.deepEqual(count(L.threadCells(12, { filed: 2.3, ci: 2.3, unfiled: 2.3, system: 0.2 })), [3, 2, 2, 0, 5]);
  assert.deepEqual(count(L.threadCells(12, { filed: 14, ci: 0, unfiled: 1, system: 0 })), [12, 0, 0, 0, 0]);
});

test('the hours of the axis are round Austin hours, also over a change of the clock', () => {
  const labels = (a, b, w = 800) => L.ticks(at(a), at(b), w, 72).map(t => words(t.text));
  assert.deepEqual(labels('2026-12-28T21:10:00-06:00', '2026-12-29T03:10:00-06:00'), ['10 PM', '11 PM', 'Tue, Dec 29', '1 AM', '2 AM', '3 AM']);
  assert.deepEqual(labels('2026-11-01T00:00:00-05:00', '2026-11-02T00:00:00-06:00', 400), ['Sun, Nov 1', '6 AM', '12 PM', '6 PM', 'Mon, Nov 2']);
  assert.deepEqual(labels('2026-12-20T12:00:00-06:00', '2026-12-24T12:00:00-06:00', 300), ['Dec 21', 'Dec 22', 'Dec 23', 'Dec 24']);
  // With more room, a day says which one it is.
  assert.deepEqual(labels('2026-12-20T12:00:00-06:00', '2026-12-22T12:00:00-06:00', 200), ['Mon, Dec 21', 'Tue, Dec 22']);
  assert.deepEqual(L.ticks(at('2026-12-28T21:10:00-06:00'), at('2026-12-29T03:10:00-06:00'), 800, 72).map(t => t.day), [false, false, true, false, false, false]);
  assert.deepEqual(labels('2026-12-28T12:00:30-06:00', '2026-12-28T12:20:00-06:00', 400), ['12:05 PM', '12:10 PM', '12:15 PM', '12:20 PM']);
});

test('the axis has a few labels also over a hundred years', () => {
  const far = L.ticks(at('2000-01-02T00:00:00Z'), at('2099-12-01T00:00:00Z'), 800, 72);
  assert.ok(far.length >= 5 && far.length <= 12, String(far.length));
});

test('an unknown time costs only what needs it', () => {
  const unknown = { low: null, high: null, basis: null, kind: 'declared' };
  // An ended job without its end has no bar, because nobody knows how long it ran.
  const ended = job({ state: 'finished', ended_at: null });
  assert.deepEqual(segments(ended, NOON).parts, []);
  assert.equal(L.endText(ended, NOON).text, 'unknown');
  assert.equal(L.runTime(ended, NOON), null);
  // A job past an end that nobody knows still runs, and is not late from its first minute.
  assert.deepEqual(segments(job({ notes: ['past_end'], end: unknown }), NOON).parts.map(p => p.look), ['run']);
  assert.equal(words(L.endText(job({ end: end('estimate', null, NOON + 78 * MIN) }), NOON).text), '1:18 PM');
  assert.equal(L.runTime(job(), NOON), HOUR);
});

test('memory and disks count as the tools of the machines do', () => {
  const GB = 2 ** 30;
  assert.deepEqual([64.5e9, 60 * GB, 1.5 * GB, 2 ** 40, 300 * 2 ** 20, 5].map(L.bytes), ['60 GB', '60 GB', '1.5 GB', '1 TB', '300 MB', '5 B']);
  assert.equal(L.bytesOf(34 * GB, 60 * GB), '34 of 60 GB');
  assert.equal(L.bytesOf(511 * GB, 1.8 * 2 ** 40), '511 GB of 1.8 TB');
});

test('a graphics card says its load, or why nobody knows it', () => {
  const card = over => ({ name: 'RTX 3060', util: 41, mem_used: 2 ** 30, mem_total: 2 ** 33, temp: 61, ...over }), none = { util: null, mem_used: null, mem_total: null, temp: null };
  const say = (gpu, missing = {}) => L.gpuText({ gpu, missing });
  assert.deepEqual(say([]), { text: 'none', all: 'none' });
  assert.deepEqual(say([card()]), { text: '41%', all: 'RTX 3060: 41%' });
  assert.deepEqual(say([card({ ...none, name: 'Radeon' })], { 'gpu.util': 'no driver' }), { text: 'no driver', all: 'Radeon: no driver' });
  assert.deepEqual(say([card({ ...none, util: 0 })], { 'gpu.temp': 'the GPU sleeps' }), { text: '0%, asleep', all: 'RTX 3060: 0%, asleep' });
  // A long reason has no room there.
  assert.deepEqual(say([card({ util: null })], { 'gpu.util': 'the driver nouveau does not say it' }), { text: 'unknown', all: 'RTX 3060: the driver nouveau does not say it' });
  assert.deepEqual(say([card({ util: null })]), { text: 'unknown', all: 'RTX 3060: unknown' });
  // Of two cards, the one with the most load.
  assert.deepEqual(say([card({ ...none, name: 'Radeon' }), card({ util: 3 }), card({ name: 'RTX 2000', util: 90 })], { 'gpu.util': 'no driver' }), { text: '90%', all: 'RTX 2000: 90%, RTX 3060: 3%, Radeon: no driver' });
});

test('the temperature says of what it is', () => {
  const say = (temps, missing = {}) => L.hottestText({ temps, missing });
  assert.deepEqual(say({ cpu: 73.4, gpu: 61 }), { text: '73 °C CPU', all: 'CPU 73 °C, GPU 61 °C' });
  assert.deepEqual(say({ cpu: null, gpu: 52 }, { 'temps.cpu': 'Windows does not give it' }), { text: '52 °C GPU', all: 'GPU 52 °C, CPU: Windows does not give it' });
  assert.deepEqual(say({ cpu: null, gpu: null }, { 'temps.cpu': 'no sensor' }), { text: 'no sensor', all: 'CPU: no sensor, GPU: unknown' });
  assert.deepEqual(say({}), { text: 'unknown', all: 'unknown' });
});

test('the fullest disk is the one with the least room', () => {
  assert.equal(L.fullestDisk([{ mount: 'a', total: null, used: 1 }, { mount: 'b', total: 9, used: 1 }]).mount, 'b');
});

test('a gap in the load stays a gap', () => {
  const load = { from: 0, to: 25, step: 10, t: [0, 10, 20], busy: [3, null, 5], by_owner: { filed: [2, null, 4], ci: [0, null, 0], unfiled: [-0.1, null, 0], system: [1, null, 1] }, by_job: { 'hil-7': [1.5, null, 0] }, memory: [1, null, 3], gpu: [null, null, null], temp: [50, null, 60] };
  const points = L.loadPoints(load), x = t => t, y = v => 100 - v;
  assert.deepEqual(points.map(p => p.to), [10, 20, 25]);
  assert.equal(L.stack(points, L.OWNERS, x, y).filed, 'M0 99V97H10V99ZM20 99V95H25V99Z');
  assert.deepEqual(points[0].jobs, [['hil-7', 1.5]]);
  assert.equal(L.pointAt(points, 10).owners, null);
  assert.equal(L.pointAt(points, 25), null);
  // One owner that nobody knows leaves the others.
  const part = L.loadPoints({ ...load, by_owner: { ...load.by_owner, ci: [] } });
  assert.deepEqual(part[0].owners, { system: 1, filed: 2, ci: null, unfiled: 0 });
  assert.equal(L.stack(part, L.OWNERS, x, y).filed, 'M0 99V97H10V99ZM20 99V95H25V99Z');
  assert.deepEqual(L.jobPoints(load, 'hil-7')[0].owners, { own: 1.5, other: 0.5, unfiled: 0, system: 1 });
});

test('runs stand in the places that they had', () => {
  const real = data('job_failed').units, { runs, places } = L.placeRuns(real.items, null);
  assert.equal(places, real.parallel);
  assert.equal(runs.length, 36);
  const run = (name, a, b) => ({ name, started_at: a, ended_at: b, exit_code: b && 0 });
  const two = L.placeRuns([run('c', 10, null), run('a', 0, 10), run('b', 0, 20), { name: 'd', started_at: null, ended_at: null }], 30);
  assert.deepEqual(two.runs.map(r => [r.item.name, r.place, r.to]), [['a', 0, 10], ['b', 1, 20], ['c', 0, 30]]);
});

test('how a run ended', () => {
  const ok = { ended_at: 5, exit_code: 0 }, none = { ended_at: 5, exit_code: null }, open = { ended_at: null, exit_code: null };
  assert.equal(L.outcome(ok, [ok], true), 'passed');
  assert.equal(L.outcome({ ended_at: 5, exit_code: 125 }, [], false), 'exit 125');
  assert.equal(L.outcome(open, [ok], true), 'running');
  assert.equal(L.outcome(open, [ok], false), 'cut off');
  // A job that prints no exit codes did not fail each run.
  assert.equal(L.outcome(none, [none], false), 'ended');
  assert.equal(L.outcome(none, [none, ok], false), 'cut off');
});

test('names lose the words that all of them share', () => {
  assert.deepEqual(L.shortNames(['syn gate-phone', 'syn gate-accel', 'syn faults-clean']), ['gate-phone', 'gate-accel', 'faults-clean']);
  assert.deepEqual(L.shortNames(['run_10', 'run_11']), ['10', '11']);
  assert.deepEqual(L.shortNames(['orion', 'lite']), ['orion', 'lite']);
  assert.deepEqual(L.shortNames(['only one']), ['only one']);
});

test('a log grows at its end', () => {
  assert.equal(L.logMore('a\nb\n', 'a\nb\nc\n'), 'c\n');
  const lines = (a, b) => Array.from({ length: b - a }, (_, i) => `run ${a + i} exit 0\n`).join('');
  assert.equal(L.logMore(lines(0, 60), lines(20, 62)), 'run 60 exit 0\nrun 61 exit 0\n');
  // The same start, but not the same lines after it: the reader needs the whole text again.
  assert.equal(L.logMore(lines(0, 60), lines(20, 50) + lines(70, 90)), null);
  assert.equal(L.logMore('a\nb\n', 'a\nb\n'), '');
  assert.equal(L.logMore('a\nb\n', 'x\ny\n'), null);
  assert.equal(L.logMore('', 'a\n'), null);
});

test('a command to copy never holds what a shell would run', () => {
  assert.deepEqual(L.shellCommands(job({ out: '~/lhre-jobs/7' })), ['lhre wait hil-7', 'lhre log hil-7 -f', 'lhre stop hil-7 --why "REASON"', 'ssh hil ls ~/lhre-jobs/7']);
  for (const out of ['~/x; rm -rf ~', '$(id)', 'a\nb', '`id`', null]) assert.ok(!L.shellCommands(job({ out })).some(c => c.startsWith('ssh')));
  assert.deepEqual(L.shellCommands(job({ id: 'hil-7; id' })), []);
});

test('filters go into the address and come back', () => {
  const f = { state: 'failed', person: 'Ada & Ben', from: '2026-12-27T18:00', to: '2026-12-28T09:00', q: '#577 tire', sort: '-time' };
  assert.deepEqual(L.readFilters(L.jobsPath(f).split('?')[1]), f);
  assert.match(L.jobsPath(f), /from=2026-12-27T18:00/);
  assert.equal(L.jobsPath({ state: '', person: null }), '/jobs');
  assert.deepEqual(L.readFilters('?q=%20&other=1'), {});
});

test('the night is from 6 PM to 9 AM', () => {
  const night = now => L.views('Ada Park', at(now)).at(-1)[1], want = { person: 'Ada Park', from: '2026-12-27T18:00', to: '2026-12-28T09:00' };
  assert.deepEqual(night('2026-12-28T07:30:00-06:00'), want);
  assert.deepEqual(night('2026-12-28T23:30:00-06:00'), want);
  assert.equal(L.views(null, NOON).length, 3);
});

test('the query for the server', () => {
  const ask = (f, before) => Object.fromEntries(new URLSearchParams(L.jobsQuery(f, NOON, 50, before)));
  assert.deepEqual(ask({ state: 'active', q: 'tire' }), { limit: '50', state: 'queued,starting,running,paused', q: 'tire' });
  assert.deepEqual(ask({ state: 'failures', machine: 'hil' }, '5~hil-3'), { limit: '50', machine: 'hil', before: '5~hil-3' });
  assert.deepEqual(ask({ time: '24h' }), { limit: '50', from: String(NOON - DAY) });
  assert.deepEqual(ask({ time: 'constructor' }), { limit: '50' });
  assert.deepEqual(ask({ from: '2026-12-28T12:00' }), { limit: '50', from: String(NOON) });
});

test('the order of the jobs', () => {
  const jobs = data('jobs').jobs, ids = sort => L.sortJobs(jobs, sort, data('now').at).map(j => j.id);
  assert.deepEqual(ids().slice(0, 4), ['hil-430', 'hil-429', 'hil-431', 'jet-sone-87']);
  assert.equal(ids('-time')[0], 'hil-422');
  assert.equal(ids('-runs')[0], 'hil-423');
  assert.deepEqual(ids('number'), ['hil-422', 'hil-423', 'hil-425', 'hil-426', 'hil-427', 'hil-428', 'hil-429', 'hil-430', 'hil-431', 'jet-sone-87']);
  assert.deepEqual(ids('constructor'), ids());
});

test('a new first page keeps the older jobs, without doubles', () => {
  const j = (id, filed_at, state = 'finished') => ({ id, filed_at, state });
  const merged = L.mergeJobs([j('d', 4), j('c', 3)], [j('c', 3, 'running'), j('b', 2), j('a', 1)]);
  assert.deepEqual(merged.map(x => x.id + x.state[0]), ['df', 'cf', 'bf', 'af']);
});
