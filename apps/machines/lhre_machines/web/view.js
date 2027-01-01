// The time that the axis shows: a length that follows the present, or a free view that a reader moved to.
// Here is how it moves, what its address is, and which pieces of time the server is asked for. No document.

import { DAY, HOUR, fromField, loadPoints, owners, toField } from './logic.js';

/** Words, the time before the present, and the time after it, so that one sees when something ends. */
export const LENGTHS = {
  '1h': ['1 h', HOUR, HOUR / 4], '3h': ['3 h', 3 * HOUR, HOUR], '6h': ['6 h', 6 * HOUR, 2 * HOUR], '12h': ['12 h', 12 * HOUR, 4 * HOUR],
  '24h': ['1 day', DAY, 3 * HOUR], '7d': ['1 week', 7 * DAY, 12 * HOUR], '30d': ['30 days', 30 * DAY, DAY],
};
const ORDER = Object.keys(LENGTHS), SHORTEST = 600, LONGEST = 31 * DAY, OLDEST = 400 * DAY;

export const follow = (length, now) => ({ length, from: now - LENGTHS[length][1], to: now + LENGTHS[length][2] });
export const isPast = (view, now) => view.to < now;

/** A free view within the limits: not too short, not too long, and not far after the present. */
function free(from, long, now) {
  long = Math.min(LONGEST, Math.max(SHORTEST, long));
  from = Math.max(now - OLDEST, Math.min(from, now + long / 4 - long));
  return { length: null, from, to: from + long };
}

/** The time of a chart. One that does not move has its `from` and `to` itself. */
export const windowOf = chart => chart.view ?? chart;

/** `usual` is the length of a page without a time in its address. */
export function readView(search, now, usual) {
  const p = new URLSearchParams(search), from = fromField(p.get('from')), to = fromField(p.get('to')), length = p.get('range') ?? p.get('past');
  if (from != null && to > from) return free(from, to - from, now);
  return follow(Object.hasOwn(LENGTHS, length) ? length : usual, now);
}
export const viewQuery = (view, usual) => view.length === usual ? '' : view.length ? `?range=${view.length}` : `?from=${toField(view.from)}&to=${toField(view.to)}`;

export const move = (view, seconds, now) => free(view.from + seconds, view.to - view.from, now);
/** `at` is the time that stays in its place, such as the one under the pointer. */
export function zoom(view, factor, at, now) {
  const old = view.to - view.from, long = Math.min(LONGEST, Math.max(SHORTEST, old * factor));
  return free(at - (at - view.from) / old * long, long, now);
}

/** Where each tool leads, or null where there is nothing more. */
export function tools(view, now) {
  const long = view.to - view.from, middle = (view.from + view.to) / 2, at = ORDER.indexOf(view.length), step = by => ORDER[at + by] ? follow(ORDER[at + by], now) : null;
  const later = move(view, long / 2, now);
  return {
    earlier: move(view, -long / 2, now), later: view.length || later.from <= view.from + 1 ? null : later,
    out: view.length ? step(1) : long >= LONGEST ? null : zoom(view, 2, middle, now), in: view.length ? step(-1) : long <= SHORTEST ? null : zoom(view, 0.5, middle, now),
  };
}

/* ---- pieces of time ----
   Each piece has a length of 1, 2, 4 ... hours and starts at a multiple of it. So a piece that was loaded
   fits again after a move, and two short ones have exactly the place of the next longer one. */

const LARGEST = 512 * HOUR; // the next one would be longer than the 31 days that the server allows
const FRESH = 300, KEEP = HOUR, AGAIN = 10;

export function tileSize({ from, to }) {
  let size = HOUR;
  while (size < to - from && size < LARGEST) size *= 2;
  return size;
}
export const tileKey = (size, start) => `${size} ${start}`;

/**
 * The pieces to ask for: those that one sees, and one more to each side, so that a move shows something at once.
 * A piece that held the present grows old soon. One that `failed` is asked for again after some seconds.
 */
export function wanted(tiles, view, now, failed = new Map()) {
  const size = tileSize(view), first = Math.floor(view.from / size), last = Math.ceil(view.to / size) - 1, out = [];
  const old = (tile, start) => now - tile.at > (tile.to < start + size ? FRESH : KEEP);
  for (const i of [...Array.from({ length: last - first + 1 }, (_, n) => first + n), first - 1, last + 1]) {
    const start = i * size, key = tileKey(size, start), tile = tiles.get(key);
    if (start < now && (!tile || old(tile, start)) && !(now - failed.get(key) < AGAIN)) out.push({ key, size, start });
  }
  return out;
}

/** For each part of a time, the piece that shows it best: one of this size, else a longer one, else shorter ones, else null. */
export function cover(tiles, from, to, size) {
  const at = (start, long) => tiles.get(tileKey(long, start));
  const part = (start, long) => {
    if (at(start, long)) return [{ from: start, to: start + long, tile: at(start, long) }];
    const halves = long > HOUR ? [...part(start, long / 2), ...part(start + long / 2, long / 2)] : [];
    return halves.some(s => s.tile) ? halves : [{ from: start, to: start + long, tile: null }];
  };
  const out = [];
  for (let start = Math.floor(from / size) * size; start < to; start += size) {
    let longer = null;
    for (let long = size; long <= LARGEST && !longer; long *= 2) longer = at(Math.floor(start / long) * long, long);
    out.push(...(longer ? [{ from: start, to: start + size, tile: longer }] : part(start, size)));
  }
  return out;
}

const clip = (points, from, to) => points.filter(p => p.to > from && p.from < to).map(p => p.from >= from && p.to <= to ? p : { ...p, from: Math.max(p.from, from), to: Math.min(p.to, to) });

/**
 * The load of a machine from all that we have: the loaded pieces, and where there are none, the `recent` load that
 * comes with each update. `blanks` are the times of which nothing came yet. They are not the same as no load.
 */
export function joinPoints(parts, pointsOf, recent, now) {
  const points = [], blanks = [];
  for (const { from, to, tile } of parts) {
    const end = Math.min(to, now), known = tile ? Math.min(end, tile.to) : from;
    if (tile) points.push(...clip(pointsOf(tile), from, known));
    if (known >= end) continue;
    const rest = clip(recent, known, end);
    points.push(...rest);
    for (const [a, b] of rest.length ? [[known, rest[0].from], [rest.at(-1).to, end]] : [[known, end]]) if (b - a > 120) blanks.push({ from: a, to: b });
  }
  return { points, blanks };
}

/** A loaded piece for the first page, from `/timeline`. The points of a machine are made when somebody asks for them. */
export function pieceOfAll(answer, at) {
  const by = new Map(answer.machines.map(m => [m.name, m])), made = new Map();
  const make = ({ by_owner }) => answer.t.map((t, i) => ({ from: t, to: Math.min(t + answer.step, answer.to), owners: owners(o => by_owner[o][i]) })).filter(p => p.from != null);
  return {
    from: answer.from, to: answer.to, at, jobs: answer.jobs, more: answer.more ?? 0, marks: name => by.get(name)?.marks ?? [],
    points(name) {
      if (!made.has(name)) made.set(name, by.has(name) ? make(by.get(name)) : []);
      return made.get(name);
    },
  };
}

/** A loaded piece for the page of one machine, from its `/load` and its jobs. */
export function pieceOfOne(load, jobs, at) {
  let made = null;
  return { from: load.from, to: load.to, at, jobs, more: 0, marks: () => [], points: () => made ??= loadPoints(load) };
}

/** What the loaded pieces know around a view: the parts with their load, and each job and each mark once. `fresh` jobs win. */
export function around(tiles, view, fresh) {
  const size = tileSize(view), parts = cover(tiles, view.from - size, view.to + size, size), pieces = [...new Set(parts.map(p => p.tile).filter(Boolean))];
  const jobs = [...new Map([...pieces.flatMap(p => p.jobs), ...fresh].map(j => [j.id, j])).values()];
  const seen = pieces.filter(p => p.to > view.from && p.from < view.to);
  return { parts, jobs, more: Math.max(0, ...seen.map(p => p.more)), marks: name => [...new Map(pieces.flatMap(p => p.marks(name)).map(m => [m.from_at, m])).values()] };
}
