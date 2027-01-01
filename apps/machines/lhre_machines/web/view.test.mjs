// The time axis: what it shows, how it moves, and what it asks the server for.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as V from './view.js';

const MIN = 60, HOUR = 3600, DAY = 86400, NOW = Date.parse('2026-12-28T18:44:00Z') / 1000; // 12:44 PM in Austin
const free = (from, to) => ({ length: null, from: NOW + from * HOUR, to: NOW + to * HOUR });
const hours = v => [v.length, Math.round((v.from - NOW) / 36) / 100, Math.round((v.to - NOW) / 36) / 100];

test('a length follows the present, and leaves room for what comes', () => {
  assert.deepEqual(hours(V.readView('', NOW, '6h')), ['6h', -6, 2]);
  assert.deepEqual(hours(V.readView('?range=7d', NOW, '6h')), ['7d', -168, 12]);
  // Links from before.
  assert.deepEqual(hours(V.readView('?past=12h', NOW, '6h')), ['12h', -12, 4]);
  for (const bad of ['?range=toString', '?range=', '?from=2026-12-28T12:00', '?from=2026-12-28T12:00&to=2026-12-28T11:00', '?from=x&to=y']) assert.equal(V.readView(bad, NOW, '24h').length, '24h', bad);
});

test('the address keeps the time, so a link shows the same', () => {
  assert.equal(V.viewQuery(V.follow('6h', NOW), '6h'), '');
  assert.equal(V.viewQuery(V.follow('7d', NOW), '6h'), '?range=7d');
  const past = free(-30, -22), link = V.viewQuery(past, '6h');
  assert.equal(link, '?from=2026-12-27T06:44&to=2026-12-27T14:44');
  assert.deepEqual(V.readView(link, NOW + 9 * DAY, '6h'), past);
});

test('a move keeps the length of the view, and ends a little after the present', () => {
  assert.deepEqual(hours(V.move(V.follow('6h', NOW), -3 * HOUR, NOW)), [null, -9, -1]);
  assert.deepEqual(hours(V.move(free(-20, -12), 99 * DAY, NOW)), [null, -6, 2]);
  // Nobody has data of ten years ago.
  const old = V.move(free(-20, -12), -4000 * DAY, NOW);
  assert.equal(old.to - old.from, 8 * HOUR);
  assert.ok(old.from > NOW - 500 * DAY);
});

test('a zoom keeps the time under the pointer in its place', () => {
  const at = NOW - 18 * HOUR, seen = V.zoom(free(-20, -12), 2, at, NOW);
  assert.deepEqual(hours(seen), [null, -22, -6]);
  assert.equal((at - seen.from) / (seen.to - seen.from), 0.25);
  const length = factor => { const v = V.zoom(free(-20, -12), factor, at, NOW); return v.to - v.from; };
  assert.deepEqual([length(1e-9), length(1e9)], [10 * MIN, 31 * DAY]);
});

test('the tools: each one has a view to go to, or none at the end', () => {
  const live = V.tools(V.follow('6h', NOW), NOW);
  assert.deepEqual(hours(live.earlier), [null, -10, -2]);
  assert.equal(live.later, null);
  // While the axis follows the present, a zoom does not let go of it.
  assert.deepEqual([live.out.length, live.in.length], ['12h', '3h']);
  assert.deepEqual([V.tools(V.follow('1h', NOW), NOW).in, V.tools(V.follow('30d', NOW), NOW).out], [null, null]);
  const past = V.tools(free(-20, -12), NOW);
  assert.deepEqual([past.earlier, past.later, past.out, past.in].map(hours), [[null, -24, -16], [null, -16, -8], [null, -24, -8], [null, -18, -14]]);
  assert.equal(V.tools(free(-31 * 24, 0), NOW).out, null);
});

test('the view is the past when the present is not in it', () => {
  assert.deepEqual([V.follow('6h', NOW), free(-9, 1), free(-9, -1)].map(v => V.isPast(v, NOW)), [false, false, true]);
});

/* ---- what is loaded ---- */

const store = (...tiles) => new Map(tiles.map(([size, start, over]) => [V.tileKey(size * HOUR, start * HOUR), { from: start * HOUR, to: (start + size) * HOUR, at: NOW, ...over }]));
const H = Math.floor(NOW / HOUR), base = Math.floor(H / 16) * 16; // the hour that begins a piece of 16 hours

test('the server is asked in pieces of fixed sizes, the seen ones first, and one more to each side', () => {
  const view = { from: (base - 7) * HOUR, to: (base + 1) * HOUR }, ask = tiles => V.wanted(tiles, view, NOW).map(t => [t.size / HOUR, t.start / HOUR - base]);
  assert.deepEqual(ask(new Map()), [[8, -8], [8, 0], [8, -16], ...(NOW > (base + 8) * HOUR ? [[8, 8]] : [])]);
  assert.deepEqual(ask(store([8, base - 8], [8, base])).map(t => t[1]).slice(0, 1), [-16]);
  // Nothing is asked for that has not begun, and no piece is longer than the server allows.
  assert.ok(V.wanted(new Map(), V.follow('6h', NOW), NOW).every(t => t.start < NOW));
  assert.ok(V.wanted(new Map(), { from: NOW - 31 * DAY, to: NOW }, NOW).every(t => t.size <= 31 * DAY));
});

test('a piece that held the present is asked for again after some minutes, another one after an hour', () => {
  const view = { from: (H - 6) * HOUR, to: (H + 2) * HOUR }, size = V.tileSize(view) / HOUR, start = Math.floor(H / size) * size;
  const again = (over, later) => V.wanted(store([size, start, over], [size, start - size, over]), view, NOW + later).map(t => t.start / HOUR - start);
  assert.ok(!again({ to: NOW }, 60).includes(0));
  assert.ok(again({ to: NOW }, 400).includes(0));
  assert.ok(!again({ to: (start) * HOUR }, 400).includes(-size));
  assert.ok(again({ to: (start) * HOUR }, 4000).includes(-size));
});

test('a piece that did not come is asked for again, but not at once', () => {
  const view = V.follow('6h', NOW), [{ key }] = V.wanted(new Map(), view, NOW), again = ago => V.wanted(new Map(), view, NOW, new Map([[key, NOW - ago]])).some(t => t.key === key);
  assert.deepEqual([again(3), again(30)], [false, true]);
});

test('until the right piece is there, a longer or some shorter ones stand in for it', () => {
  const seen = (tiles, size = 8) => V.cover(tiles, base * HOUR, (base + 16) * HOUR, size * HOUR).map(s => [s.from / HOUR - base, s.to / HOUR - base, s.tile && (s.tile.to - s.tile.from) / HOUR]);
  assert.deepEqual(seen(new Map()), [[0, 8, null], [8, 16, null]]);
  assert.deepEqual(seen(store([8, base])), [[0, 8, 8], [8, 16, null]]);
  assert.deepEqual(seen(store([16, base])), [[0, 8, 16], [8, 16, 16]]);
  assert.deepEqual(seen(store([4, base + 4])), [[0, 4, null], [4, 8, 4], [8, 16, null]]);
});

test('the points of a machine: loaded pieces, then the recent load, and a blank where nothing came yet', () => {
  const points = (from, to, step = 1) => Array.from({ length: (to - from) / step }, (_, i) => ({ from: (from + i * step) * HOUR, to: (from + (i + 1) * step) * HOUR, n: step }));
  const cover = [{ from: 0, to: 8 * HOUR, tile: null }, { from: 8 * HOUR, to: 16 * HOUR, tile: { to: 16 * HOUR, points: points(8, 16, 2) } }, { from: 16 * HOUR, to: 24 * HOUR, tile: { to: 18 * HOUR, points: points(16, 18, 2) } }];
  const { points: all, blanks } = V.joinPoints(cover, tile => tile.points, points(5, 21), 21 * HOUR);
  assert.deepEqual(all.map(p => [p.from / HOUR, p.n]), [[5, 1], [6, 1], [7, 1], [8, 2], [10, 2], [12, 2], [14, 2], [16, 2], [18, 1], [19, 1], [20, 1]]);
  // A long piece that stands in for a short one gives only the part that is asked for.
  const long = { to: 40 * HOUR, points: points(0, 40, 10) };
  assert.deepEqual(V.joinPoints([{ from: 8 * HOUR, to: 16 * HOUR, tile: long }], tile => tile.points, [], 99 * HOUR).points.map(p => [p.from / HOUR, p.to / HOUR]), [[8, 10], [10, 16]]);
  // The time after the present is no blank.
  assert.deepEqual(blanks.map(b => [b.from / HOUR, b.to / HOUR]), [[0, 5]]);
});
