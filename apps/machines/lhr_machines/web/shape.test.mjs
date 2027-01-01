// One wrong value in an answer of the server must cost that value, and not the page.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import * as shape from './shape.js';
import { h } from './dom.js';
import { howPage } from './how.js';
import { jobPage } from './job.js';
import { jobsPage } from './jobs.js';
import { machinePage } from './machine.js';
import { nowPage } from './now.js';
import { usePage } from './use.js';
import { follow, pieceOfAll, pieceOfOne } from './view.js';

const data = name => JSON.parse(readFileSync(new URL(`../../testdata/${name}.json`, import.meta.url)));
const NOW = data('now').at;

/** A page as its nodes and texts. Each chart is drawn, and each handler of the pointer gets its points. */
function draw(page, now = NOW, width = WIDTH) {
  const nodes = [], ctx = {
    now, scale: 1, small: false, measure: t => t.length * 7, open: new Set(['values', 'runs', ...OPEN]), names: ['Ada Park'], claims: new Map(), memory: () => ({}), change() {}, toggle() {}, go() {}, copy() {}, more() {},
    pointer: opt => { for (const p of (opt.points || []).slice(0, 3)) visit(h('div', null, opt.title?.(p), opt.only?.(p), opt.more?.(p))); return {}; },
  };
  function visit(n) {
    nodes.push(n);
    for (const k of n.attrs?.draw ? h('div', null, n.attrs.draw(width)).kids : n.kids || []) visit(k);
  }
  h('div', null, page(ctx)).kids.forEach(visit);
  return nodes;
}
let WIDTH = 900;
const OPEN = data('machine').work.groups.map(g => g.key);
const words = nodes => nodes.filter(n => typeof n === 'string').join(' ').replaceAll('\u00a0', ' ');

/* ---- small answers, so that each value can be wrong once ---- */

const shortLoad = () => Object.fromEntries(Object.entries(data('load')).map(([k, v]) => [k, Array.isArray(v) ? v.slice(-6) : k === 'by_owner' ? Object.fromEntries(Object.entries(v).map(([o, x]) => [o, x.slice(-6)])) : v]));
const few = () => {
  const a = data('now');
  a.machines = [a.machines[0], a.machines.find(m => m.power || m.sample?.power), a.machines.find(m => m.name === 'beam-machine')];
  a.jobs = [a.jobs[0], a.jobs.find(j => j.state === 'queued'), a.jobs.find(j => j.id === 'hil-423'), a.jobs.find(j => j.state === 'stopped')];
  for (const m of a.machines) { m.spark.points = m.spark.points.slice(-12); m.more = 340; }
  a.attention = a.attention.slice(0, 2);
  return a;
};
const oneJob = name => { const a = data(name); a.units.items = a.units.items.slice(-6); a.load = { ...shortLoad(), from: a.started_at, by_job: {} }; a.actions = [{ at: a.started_at + 60, what: 'pause', person: 'Ben Ortiz', reason: 'demo' }]; a.other_load ||= { mean: 2, max: 3, jobs: ['hil-9'] }; a.after = ['hil-1']; a.notes = ['past_end']; return a; };
const oneMachine = () => { const a = data('machine'); a.jobs = a.jobs.slice(0, 2); a.more = 340; a.week = { online: 1, in_use: 0.5, load: 0.2, tracked_since: NOW - 9e5 }; a.spark = null; a.marks = [{ ...a.mark, state: 'closed', person: 'Ben Ortiz', reason: 'new disk', from_at: a.sample.at - 900 }, { ...a.mark, state: 'reserved', person: 'Dee Ito', from_at: a.sample.at - 9000 }]; return a; };

const shares = { online: 0.9, in_use: 0.5, load: 0.2, by_owner: { filed: 0.1, ci: 0, unfiled: 0.05, system: 0.05 } };
const fewUses = () => {
  const from = NOW - 2 * 86400, u = { ...shares, up_since: from, tracked_since: from, days: [1, 2].map(n => ({ at: NOW - n * 86400, ...shares })), hours: [1, 2].map(n => ({ at: NOW - n * 3600, ...shares })) };
  return structuredClone({ from, to: NOW, team: u, machines: [{ name: 'hil', ...u }, { name: 'red-mesa', ...u, in_use: null, load: null, by_owner: null }] });
};

/** Loaded pieces that have all of the time, for an axis of this length. */
const axis = (length, piece) => ({ view: follow(length, NOW), tiles: { get: () => piece } });
const oneAxis = (load, jobs) => axis('24h', load && pieceOfOne(load, jobs, NOW));
const fewTimes = () => {
  const load = shortLoad(), a = few(), lane = (name, mark) => ({ name, threads: 48, by_owner: structuredClone(load.by_owner), marks: [{ ...a.machines[0].mark, state: mark, person: 'Ben Ortiz', reason: 'new disk', from_at: NOW - 9000, ended_at: NOW - 5000 }] });
  return { from: load.from, to: load.to, step: load.step, t: load.t, jobs: a.jobs, more: 0, machines: [lane('hil', 'closed'), lane('beam-machine', 'reserved')] };
};

/** Without its number, a job is not found. */
const drawJob = a => { const job = shape.job(a); return job && draw(ctx => jobPage({ job, now: shape.now(few()) }, ctx)); };

const ANSWERS = {
  now: [few, a => draw(ctx => nowPage({ now: shape.now(a), ...axis('6h') }, ctx)), ['jet-sone', 'beam-machine', 'hil-431', 'GitHub CI']],
  how: [() => ({ ...few(), jobs: [], attention: [], ci: null, machines: few().machines.slice(2) }), a => draw(ctx => howPage({ now: shape.now(a) }, ctx)), ['Move the mouse']],
  list: [() => ({ jobs: few().jobs, before: '5~hil-1' }), a => draw(ctx => jobsPage({ list: shape.jobs(a), now: shape.now(few()), me: shape.me(data('me')), search: '' }, ctx)), ['hil-431', 'hil-422']],
  use: [fewUses, a => { const use = shape.use(a); return use && draw(ctx => usePage({ use, now: shape.now(few()), search: '' }, ctx)); }, ['Use of our machines', 'hil', 'red-mesa']],
  me: [() => data('me'), a => draw(ctx => jobsPage({ list: shape.jobs({ jobs: few().jobs }), now: shape.now(few()), me: shape.me(a), search: '' }, ctx)), ['hil-430', 'hil-431']],
  machine: [oneMachine, a => { const m = shape.machine(a); return draw(ctx => machinePage({ machine: m, ...oneAxis(shape.load(shortLoad()), m.jobs) }, ctx)); }, ['Work now', 'Jobs here', 'All jobs on']],
  load: [shortLoad, a => { const m = shape.machine(oneMachine()); return draw(ctx => machinePage({ machine: m, ...oneAxis(shape.load(a), m.jobs) }, ctx)); }, ['Work now', 'gz sim -s orion planner_kill_corner', '476 GB of 1.6 TB']],
  times: [fewTimes, a => { const t = shape.timeline(a); return t && draw(ctx => nowPage({ now: shape.now(few()), ...axis('6h', pieceOfAll(t, NOW)) }, ctx)); }, ['hil', 'beam-machine', 'GitHub CI', 'Running and waiting']],
  running: [() => oneJob('job'), drawJob, ['Log', 'Command', 'bash again2.sh']],
  failed: [() => oneJob('job_failed'), drawJob, ['Log', 'Command', 'bash tire.sh']],
};

/** Each place in an answer: the path to it. Of a long list, the first entry stands for all. Jobs differ, so each one counts. */
function places(value, path = []) {
  const here = path.length ? [path] : [];
  if (Array.isArray(value)) return [...here, ...value.slice(0, path.at(-1) === 'jobs' ? 4 : 1).flatMap((v, i) => places(v, [...path, i]))];
  return value && typeof value === 'object' ? [...here, ...Object.entries(value).flatMap(([k, v]) => places(v, [...path, k]))] : here;
}
const GONE = Symbol('gone');
const put = (answer, path, value) => {
  const at = path.slice(0, -1).reduce((v, k) => v[k], answer);
  if (value !== GONE) at[path.at(-1)] = value;
  else if (Array.isArray(at)) at.splice(path.at(-1), 1);
  else delete at[path.at(-1)];
  return answer;
};

// A record that looks like a node, as somebody could write it into a job.
const META = { tag: 'meta', attrs: { 'http-equiv': 'refresh', content: '0;url=https://evil.example' }, kids: [] };
const WRONG = {
  nothing: null, missing: GONE, 'a node': META, 'a list with a node': [[META]], 'an object without a text': { toString: 1, valueOf: null }, 'an empty list': [],
  'a text': 'constructor', 'no text': '', zero: 0, negative: -7, 'a huge number': 1e300, 'the year 275760': 8640000000000, 'the year 5138': 99999999999, yes: true,
};

const UGLY = /undefined|NaN|Infinity|\[object|\bnull\b/, FAR = /\d{4} days|, \d{5,6}\b/;
/** What a reader would see go wrong, or null. */
function fault(page, answer, rest, own) {
  let nodes;
  try { nodes = page(answer); } catch (error) { return error.stack.split('\n').slice(0, 3).join(' '); }
  if (!nodes) return null;
  if (nodes.some(n => n.tag === 'meta')) return 'a record became an element';
  const text = words(nodes), ugly = UGLY.exec(text) || FAR.exec(text);
  if (ugly) return `the page says "${text.slice(Math.max(0, ugly.index - 40), ugly.index + 30)}"`;
  for (const [k, v] of nodes.flatMap(n => Object.entries(n.attrs || {}))) if (k !== 'key' && ['string', 'number'].includes(typeof v) && UGLY.test(v)) return `${k} is ${String(v).slice(0, 80)}`;
  // The change can take away its own list or record, but nothing beside it.
  const gone = rest.find(fact => !own.includes(fact) && !text.includes(fact));
  return gone ? `"${gone}" is gone` : null;
}

for (const [name, [make, page, rest]] of Object.entries(ANSWERS)) {
  test(`${name}: each value can be wrong, and the rest of the page stays`, () => {
    const good = JSON.stringify(make()), again = () => JSON.parse(good), faults = [];
    for (const path of places(again())) {
      const own = JSON.stringify(path.slice(0, 2).reduce((v, k) => v[k], again()) ?? null);
      for (const [what, value] of Object.entries(WRONG)) {
        const found = fault(page, put(again(), path, value), rest, own);
        if (found) faults.push(`${path.join('.')} is ${what}: ${found}`);
      }
    }
    assert.deepEqual(faults, []);
  });
}

test('each page can be drawn in a window of each width', () => {
  // A window that the system hides has a width of 0.
  const found = [];
  for (WIDTH of [0, 1, 40, 5000]) for (const [name, [make, page, rest]] of Object.entries(ANSWERS)) found.push(fault(page, make(), rest, ''));
  WIDTH = 900;
  assert.deepEqual(found.filter(Boolean), []);
});

test('the door keeps each good value', () => {
  const same = (shaped, raw, path) => {
    if (raw == null || shaped === raw) return;
    if (shaped && typeof shaped === 'object') return Object.entries(shaped).forEach(([k, v]) => same(v, raw[k], `${path}.${k}`));
    assert.equal(shaped, raw, path);
  };
  same(shape.now(data('now')), data('now'), 'now');
  same(shape.machine(data('machine')), data('machine'), 'machine');
  same(shape.machine(data('machine_beam')), data('machine_beam'), 'beam');
  same(shape.load(data('load')), data('load'), 'load');
  for (const name of ['job', 'job_failed']) same(shape.job(data(name)), data(name), name);
  for (const j of data('jobs').jobs) same(shape.job(j), j, j.id);
});

test('a record without what it needs is not a record', () => {
  const load = data('load'), job = data('job'), spark = few().machines[0].spark;
  for (const field of ['from', 'to', 'step']) assert.equal(shape.load({ ...load, [field]: null }), null, field);
  assert.equal(shape.load({ ...load, step: 0 }), null);
  const machineWith = spark => shape.machine({ ...data('machine'), spark }).spark;
  assert.equal(machineWith({ ...spark, step: 0 }), null);
  assert.equal(machineWith(spark).points.length, 12);
  // The number of a job becomes an address and a command.
  for (const id of ['hil 430', 'hil-430/../../x', '<b>', 'x'.repeat(101), '', 430]) assert.equal(shape.job({ ...job, id }), null);
  assert.deepEqual(shape.job({ ...job, after: ['hil-1', '../x', null] }).after, ['hil-1']);
});

test('a list without end is cut, and the page stays small', () => {
  const many = Array(100000), a = few(), j = a.jobs[0];
  Object.assign(j, { actions: many.fill(j.login), notes: many.slice().fill('stalled'), refs: many.slice().fill('#1'), steps: many.slice().fill({ name: 'x' }), units: { ...j.units, items: many.slice().fill({ name: 'x' }) } });
  a.machines[0].sample.disks = many.slice().fill({ mount: '/', total: 9, used: 1 });
  a.attention = many.slice().fill(a.attention[0]);
  const nodes = draw(ctx => nowPage({ now: shape.now(a), ...axis('6h') }, ctx));
  assert.ok(nodes.length < 20000, String(nodes.length));
  assert.ok(draw(ctx => jobPage({ job: shape.job(j), now: null }, ctx)).length < 20000);
  assert.ok(words(nodes).includes('hil-431'));
  assert.equal(shape.job({ ...j, title: 'x'.repeat(1e6) }).title.length, 2000);
});

test('only h makes a node', () => {
  const kids = h('p', null, 'text', 7, META, { a: 1 }, true, [[['deep']]], () => 1, null, false, '').kids;
  assert.deepEqual(kids, ['text', '7', 'unknown', 'unknown', 'unknown', 'deep', 'unknown']);
  assert.equal(h('p', null, h('b', null, 'x')).kids[0].tag, 'b');
  // JSON can hold neither a symbol nor a prototype.
  assert.equal(h('p', null, JSON.parse('{"__proto__": {"tag": "meta"}, "tag": "meta", "kids": []}')).kids[0], 'unknown');
  let deep = 'x';
  for (let i = 0; i < 60000; i++) deep = [deep];
  assert.deepEqual(h('p', null, deep).kids, ['unknown']);
});

test('a note that this site does not know is shown, and a job that gave way says why', () => {
  const a = few();
  a.jobs[1].notes = ['gave_way', 'new_idea', 'constructor'];
  const text = words(draw(ctx => nowPage({ now: shape.now(a), ...axis('6h') }, ctx)));
  for (const word of ['gave way', 'new idea', 'constructor']) assert.ok(text.includes(word), word);
});
