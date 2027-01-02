// How much the machines are used: the shares, the columns of the days, and what the page says about them.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import * as shape from './shape.js';
import { howPage } from './how.js';
import { machinePage } from './machine.js';
import { follow } from './view.js';
import { columns, percents, readUse, timeParts, useFrom, usePage } from './use.js';
import { windowOf } from './view.js';

const data = name => JSON.parse(readFileSync(new URL(`../../testdata/${name}.json`, import.meta.url)));
const HOUR = 3600, DAY = 86400, NOW = data('now').at; // Monday, December 28, 2026, 12:44 PM in Austin
const at = iso => Date.parse(iso) / 1000;
const near = (a, b, far = 1e-6) => assert.ok(Math.abs(a - b) < far, `${a} is not ${b}`);

const day = (t, online = 1, in_use = 0.5, load = 0.2) => ({ at: t, online, in_use, load, by_owner: { filed: load, ci: 0, unfiled: 0, system: 0 } });
const spread = (load, filed = load, ci = 0, unfiled = 0) => ({ filed, ci, unfiled, system: load - filed - ci - unfiled });
/** An answer of the server for these machines, which were all tracked since `tracked`. */
function answer(name = '7d', tracked = at('2026-11-02T06:00:00Z'), change = () => {}) {
  const from = useFrom(name, NOW), each = (step, make) => { const out = []; for (let t = from; t < NOW; t += step) out.push(t + step <= tracked ? null : make(t)); return out; };
  const entry = (machine, online, in_use, load, by_owner) => ({
    name: machine, online, in_use, load, by_owner, up_since: NOW - 27.4 * DAY, tracked_since: tracked,
    days: each(DAY, t => day(t, online, in_use, load)), hours: name === '7d' ? each(HOUR, t => day(t, online, in_use, load)) : null,
  });
  const a = { from, to: NOW, team: { ...entry(undefined, 0.91, 0.67, 0.18, spread(0.18, 0.12, 0.03, 0.02)), up_since: null }, machines: [
    entry('hil', 1, 0.8, 0.31, spread(0.31, 0.2, 0.08, 0.02)), entry('jet-sone', 0.5, 1, 0.02, spread(0.02)), entry('telem-server', 1, 0, 0.004, spread(0.004, 0)),
    entry('beam-machine', 1, 0.3, 0.12, spread(0.12, 0.02, 0, 0.09)), { ...entry('red-mesa', 0.9, null, null, null), up_since: null }, entry('bevo-orion', 0, null, null, null)] };
  change(a);
  return a;
}
const all = (page, now = NOW) => {
  const ctx = { now, scale: 1, small: false, measure: t => t.length * 7, open: new Set(['use-days', 'values']), pointer: opt => { assert.ok(windowOf(opt).to > windowOf(opt).from); for (const p of opt.points.slice(-2)) visit({ kids: [opt.title?.(p), opt.only?.(p)].flat(9).filter(Boolean) }); return {}; }, names: [], claims: new Map(), memory: () => ({}), change() {}, toggle() {}, go() {}, copy() {}, more() {} };
  const nodes = [], visit = n => { nodes.push(n); for (const k of [n.attrs?.draw ? n.attrs.draw(600) : n.kids || []].flat(Infinity)) if (k != null && k !== false) visit(k); };
  [page(ctx)].flat(Infinity).filter(Boolean).forEach(visit);
  return nodes;
};
const text = nodes => nodes.filter(n => typeof n !== 'object').join(' ').replaceAll('\u00a0', ' ').replace(/ +/g, ' ').replace(/ ([.,])/g, '$1');
const inside = node => text((function visit(n) { return typeof n === 'object' ? [n, ...n.kids.flatMap(visit)] : [n]; })(node));
const row = (nodes, name) => inside(nodes.find(n => n.attrs?.['aria-label'] === name));
const draw = (a, search = '') => all(ctx => usePage({ use: shape.use(a), now: shape.now(data('now')), search }, ctx));

test('the time splits into in use, idle and offline, and the parts make one whole', () => {
  const p = timeParts({ online: 0.9, in_use: 0.6 });
  near(p.use, 0.54); near(p.idle, 0.36); near(p.off, 0.1); assert.equal(p.unseen, 0);
  // A machine that only answers to Tailscale: nobody knows if it was idle.
  assert.deepEqual(timeParts({ online: 1, in_use: null }), { use: 0, idle: 0, off: 0, unseen: 1 });
  assert.deepEqual(timeParts({ online: 0, in_use: null }), { use: 0, idle: 0, off: 1, unseen: 0 });
  assert.equal(timeParts({ online: null, in_use: null }), null);
});

test('whole percents add up, and a small part is not nothing', () => {
  assert.deepEqual(percents([1 / 3, 1 / 3, 1 / 3]), ['34%', '33%', '33%']);
  assert.deepEqual(percents([0.996, 0.004, 0]), ['over 99%', 'under 1%', '0%']);
  assert.deepEqual(percents([0.12, 0.034, 0.022], 0.176), ['12%', '4%', '2%']);
  assert.deepEqual(percents([1, 0]), ['100%', '0%']);
});

test('a range starts at midnight in Austin, and today is its last day', () => {
  assert.equal(useFrom('7d', NOW), at('2026-12-22T06:00:00Z'));
  // Over the change of the clock on November 1, 2026.
  assert.equal(useFrom('7d', at('2026-11-03T18:00:00Z')), at('2026-10-28T05:00:00Z'));
  assert.deepEqual(['', '?range=30d', '?range=1y', '?range=constructor'].map(readUse), ['7d', '30d', '1y', '7d']);
});

test('a column has the hours of its day, and time that nobody measured is never idle', () => {
  const from = useFrom('7d', NOW), tracked = at('2026-12-26T04:00:00Z'); // 10 PM on December 25
  const u = { tracked_since: tracked, days: [null, null, null, day(at('2026-12-25T06:00:00Z')), day(at('2026-12-26T06:00:00Z'), 0, null, null), day(at('2026-12-27T06:00:00Z'), 1, null, null), day(at('2026-12-28T06:00:00Z'), 1, 1)], hours: null };
  const cols = columns(u, { from, to: NOW }, DAY), h = key => cols.map(c => Math.round(c[key] / 360) / 10);
  assert.deepEqual(h('lost'), [24, 24, 24, 22, 0, 0, 0]);
  assert.deepEqual(h('use'), [0, 0, 0, 1, 0, 0, 12.7]);
  assert.deepEqual(h('idle'), [0, 0, 0, 1, 0, 0, 0]);
  assert.deepEqual(h('off'), [0, 0, 0, 0, 24, 0, 0]);
  assert.deepEqual(h('unseen'), [0, 0, 0, 0, 0, 24, 0]);
  // Weeks hold the sum of their days, and begin on Monday.
  const weeks = columns(u, { from, to: NOW }, 7 * DAY);
  assert.deepEqual(weeks.map(w => w.from), [at('2026-12-21T06:00:00Z'), at('2026-12-28T06:00:00Z')]);
  near(weeks[0].lost, 94 * HOUR); near(weeks[0].use, HOUR);
});

test('the page answers for the team in one sentence, and then for each machine', () => {
  const page = draw(answer()), words = text(page);
  assert.match(words, /In the last 7 days, our machines were in use 61% of the time\./);
  assert.match(words, /For 30% of it they were online and idle, and for 9% they were offline\./);
  assert.match(words, /While they were online, 18% of their threads were busy\./);
  assert.match(row(page, 'hil'), /up 27 days .*80% in use, 20% idle .*31% of 48 threads/);
  assert.match(row(page, 'hil'), /filed jobs 20%, CI 8%, unfiled 2%/);
  // Always in use, and nearly no load.
  assert.match(row(page, 'jet-sone'), /50% in use, 50% offline .*2% of 12 threads/);
  assert.match(row(page, 'telem-server'), /0% in use, 100% idle .*under 1% of 48 threads/);
  assert.match(row(page, 'beam-machine'), /people 9%/);
  assert.match(row(page, 'red-mesa'), /90% online, use not measured, 10% offline/);
  // One fact, one time: the left column says "offline since".
  assert.match(row(page, 'bevo-orion'), /^bevo-orion offline since Dec 8 Time Load$/);
  assert.match(row(draw(answer('30d'), '?range=30d'), 'bevo-orion'), /100% offline/);
  assert.doesNotMatch(row(page, 'red-mesa'), /idle/);
  assert.match(words, /Not in the numbers above/);
});

test('data that is younger than the range says so, in the sentence and as its own part', () => {
  const young = draw(answer('7d', NOW - 2.2 * HOUR)), words = text(young);
  assert.match(words, /Since 10:32 AM, our machines were in use/);
  assert.match(words, /We measure since then, for 2 h 12 min/);
  assert.doesNotMatch(words, /In the last 7 days, our/);
  // One machine came later than the others.
  const late = draw(answer('30d', undefined, a => { a.machines[1].tracked_since = NOW - 10 * DAY; a.machines[1].days.fill(null, 0, 20); }), '?range=30d');
  assert.match(text(late), /In the last 30 days, our machines/);
  assert.match(row(late, 'jet-sone'), /measured since Dec 18/);
  assert.doesNotMatch(row(late, 'hil'), /measured since/);
  const bar = name => late.find(n => n.attrs?.['aria-label'] === name).kids.flatMap(function visit(n) { return typeof n === 'object' ? [n, ...n.kids.flatMap(visit)] : []; }).find(n => n.attrs.class === 'split spent').kids;
  assert.deepEqual(bar('hil').map(n => n.attrs.class), ['counted']);
  assert.deepEqual(bar('jet-sone').map(n => n.attrs.class), ['counted', 'none']);
});

test('nobody measured anything', () => {
  const page = draw(answer('7d', null, a => { for (const u of [a.team, ...a.machines]) Object.assign(u, { online: null, in_use: null, load: null, by_owner: null, tracked_since: null, up_since: null, days: u.days.map(() => null), hours: null }); }));
  assert.match(text(page), /Nobody has measured our machines yet\./);
  assert.match(row(page, 'hil'), /not measured/);
  assert.doesNotMatch(text(page), /our machines were|undefined|NaN/);
  assert.match(text(draw({ ...answer(), machines: [] })), /No machine/);
});

test('a year has weeks, and 7 days have hours', () => {
  const count = (a, search) => { const svg = draw(a, search).find(n => n.tag === 'svg' && n.attrs['data-columns']); return svg.attrs['data-columns']; };
  assert.equal(count(answer('7d')), 7);
  assert.equal(count(answer('30d'), '?range=30d'), 30);
  assert.equal(count(answer('1y'), '?range=1y'), 53);
  // Each hour stands at its place in the day. Without hours, the day is a stack.
  const night = answer('7d', undefined, a => { a.machines = a.machines.slice(0, 1); for (const h of a.machines[0].hours) h.in_use = (h.at - a.from) / HOUR % 24 < 12 ? 1 : 0; });
  const used = nodes => nodes.filter(n => n.attrs?.class?.startsWith?.('u-use')).map(n => n.attrs.d).join('');
  assert.match(used(draw(night)), /^(M[\d.]+ 0V24H[\d.]+V0Z)+$/);
  night.machines[0].hours = null;
  assert.doesNotMatch(used(draw(night)), / 0V24H/);
});

test('the table has each day of each machine', () => {
  const page = draw(answer('30d'), '?range=30d'), table = page.find(n => n.tag === 'table');
  assert.match(inside(table), /^Day hil jet-sone telem-server beam-machine red-mesa bevo-orion Mon, Dec 28 80% 50% 0% 30% not measured offline/);
});

test('the page of a machine has one line about its week', () => {
  const draw = week => all(ctx => machinePage({ machine: { ...shape.machine(data('machine')), ...shape.machine({ ...data('machine'), week }) }, view: follow('24h', NOW), tiles: new Map() }, ctx));
  const words = text(draw({ online: 0.9, in_use: 0.6, load: 0.31, tracked_since: NOW - 40 * DAY }));
  assert.match(words, /In the last 7 days: 54% in use, 36% idle, 10% offline\. Load: 31% of the threads\. Use of all machines/);
  assert.match(text(draw({ online: 1, in_use: 1, load: 0.31, tracked_since: NOW - 3 * HOUR })), /Since 9:44 AM: 100% in use\./);
  for (const week of [undefined, null, { online: null, in_use: null, load: null, tracked_since: null }]) assert.doesNotMatch(text(draw(week)), /Use of all machines/);
});

test('the page for everybody says where the use is', () => {
  const nodes = all(ctx => howPage({ now: null }, ctx));
  assert.ok(nodes.some(n => n.tag === 'a' && n.attrs.href === '/use'));
});
