// What stands on the time axis: a job, a claim or another mark of a machine, CI, and work that nobody filed.
// Each of them is a bar with the same parts in the same order, so that a reader learns it once:
// [icon] [person] [title] ....... [time]. `layoutBars` gives each bar its place and as many parts as fit.

import { PLACES, active, fit, hasFailure, lastAction, placeInLine, runTime, sentence } from './logic.js';

/** The sign of CI. It stands where a person stands. */
export const CI = 'CI';

/** A length of time where there is little room: `26 min`, `1 h 10`, `2 d 3 h`. */
export function brief(s) {
  s = Math.max(0, Math.round(s));
  const min = Math.floor(s / 60), h = Math.floor(min / 60), d = Math.floor(h / 24);
  if (s < 60) return `${s} s`;
  if (h < 1) return `${min} min`;
  if (d < 1) return min % 60 ? `${h} h ${String(min % 60).padStart(2, '0')}` : `${h} h`;
  return h % 24 ? `${d} d ${h % 24} h` : `${d} d`;
}

/** `AP` for Ada Park. Two people can claim a computer together: `AP BO`. */
export function initials(person) {
  if (!person || person === 'unknown') return '?';
  return person.split(' and ').slice(0, 2).map(name => {
    const words = name.trim().split(/\s+/);
    return [words[0], words.length > 1 ? words.at(-1) : ''].map(w => [...w][0] || '').join('').toUpperCase();
  }).join(' ') || '?';
}

/* ---- the time of a job ---- */

/** When a waiting job can start: after the jobs that it waits for, else when the machine is free. */
export function startOf(job, jobs, free) {
  const before = jobs.filter(j => job.after.includes(j.id) && active(j));
  if (!before.length) return free?.low ?? null;
  return before.some(j => j.end.low == null) ? null : Math.max(...before.map(j => j.end.low));
}

/**
 * The parts of a job's bar in time. The look of a part is `done`, `run`, `late` (after its end),
 * `hold` (paused), `next` (to the early end), `next-late` (to the late end), `wait` or `wait-late`.
 */
export function segments(job, now, startAt = null) {
  const parts = [], { kind, low, high } = job.end;
  const add = (from, to, look) => { if (to > from) parts.push({ from, to, look }); };
  if (job.state === 'queued') {
    if (startAt == null || low == null) return { parts, stub: Math.max(startAt ?? now, now) };
    add(Math.max(startAt, now), low, 'wait');
    add(Math.max(startAt, now, low), high, 'wait-late');
    return { parts };
  }
  if (job.started_at == null) return { parts };
  // Without its end, nobody can draw how long an ended job ran.
  if (!active(job) && job.ended_at == null) return { parts };
  const ended = !active(job), last = ended ? job.ended_at : now, look = ended ? 'done' : 'run';
  const due = !ended && high != null && job.notes.includes('past_end') ? high : Infinity;
  let from = job.started_at, held = false;
  for (const { at, what } of [...job.actions.filter(a => a.at != null && (a.what === 'pause' || a.what === 'resume')), { at: last }]) {
    if (held) add(from, at, 'hold');
    else {
      add(from, Math.min(at, due), look);
      add(Math.max(from, due), at, 'late');
    }
    from = at;
    held = what === 'pause';
  }
  // A job that took no time still is a job.
  if (!parts.length) parts.push({ from: last, to: last, look });
  if (ended) return { parts };
  if (kind === 'indefinite') return { parts, open: true };
  if (high == null) return { parts };
  add(now, kind === 'estimate' ? low : high, 'next');
  if (kind !== 'estimate') return { parts, cap: { at: high, kind } };
  add(Math.max(low, now), high, 'next-late');
  return { parts };
}

/** The time that is left, or that the job took. Of an estimate, the middle. */
function timeOf(job, now, startAt) {
  const { kind, low, high } = job.end, ran = runTime(job, now);
  if (!active(job)) return ran == null ? null : `took ${brief(ran)}`;
  if (job.state === 'queued') return startAt > now ? `starts in ${brief(startAt - now)}` : job.filed_at == null ? null : `waits ${brief(now - job.filed_at)}`;
  if (job.state === 'paused') { const pause = lastAction(job); return pause?.at == null ? 'paused' : `paused ${brief(now - pause.at)}`; }
  if (kind === 'indefinite') return 'no end';
  if (high == null) return ran == null ? null : `${brief(ran)} so far`;
  const left = (kind === 'estimate' ? ((low ?? high) + high) / 2 : high) - now;
  return left < 0 ? `${brief(-left)} over` : `${brief(left)} left`;
}

/* ---- the bars ---- */

export function jobBar(job, now, startAt = null) {
  const edge = job.state === 'failed' || job.state === 'lost' ? 'bad' : hasFailure(job) || job.notes.includes('stalled') ? 'look' : null;
  return {
    kind: 'job', key: job.id, job, person: job.person, title: job.title, fact: timeOf(job, now, startAt), href: `/j/${encodeURIComponent(job.id)}`,
    icon: edge === 'look' || (active(job) && job.notes.includes('past_end')) ? 'look' : job.state, edge, alone: job.needs.exclusive,
    order: placeInLine(job), start: job.started_at ?? job.filed_at ?? 0, ...segments(job, now, startAt),
  };
}

const MARKS = { reserved: ['held', 'Reserved'], exclusive: ['alone', 'Exclusive'], paused: ['stop', 'Queue paused'], closed: ['shut', 'Closed'] };
/** What a person declared about the whole machine, or null while it is open. */
export function markBar(mark, now, yields = false) {
  if (!Object.hasOwn(MARKS, mark.state)) return null;
  const [look, word] = MARKS[mark.state], claim = yields && mark.state === 'reserved', from = mark.from_at ?? -Infinity, ended = mark.ended_at ?? null;
  // A claim without a reason of a person says where somebody claimed it.
  const why = claim && (!mark.reason || /^claimed( (in|on|at|through) .*)?$/i.test(mark.reason)) ? PLACES[mark.via] || 'claimed' : mark.reason;
  const left = mark.until_at == null ? null : mark.until_at - now;
  return {
    kind: 'mark', key: `mark ${mark.state} ${mark.from_at}`, mark, person: mark.person, title: why ? sentence(why) : word, icon: mark.state, edge: null, order: -1, start: from,
    fact: ended != null ? (mark.from_at == null ? null : `took ${brief(ended - from)}`) : left != null ? (left < 0 ? `${brief(-left)} over` : `${brief(left)} left`) : claim || mark.until_kind === 'indefinite' ? 'no end' : null,
    parts: [{ from, to: ended ?? (left == null ? Infinity : Math.max(mark.until_at, now)), look }],
  };
}

const soFar = (from, now) => from == null ? null : `${brief(now - from)} so far`;
const running = (from, now, look) => ({ parts: from == null ? [] : [{ from, to: now, look }], order: 0, start: from ?? 0 });

/** One run on the machines of GitHub. */
export const runBar = (run, now) => ({
  kind: 'ci', key: `${run.url} ${run.title}`, person: CI, title: run.title, icon: 'running', edge: null, href: run.url, fact: soFar(run.started_at, now), words: ['CI', run.title, run.ref, run.actor], ...running(run.started_at, now, 'run'),
});

/** Work on a machine that is no job: CI, and what nobody filed. A login that does nothing gets no bar. */
export const workBars = (work, now) => (work?.groups || []).filter(g => (g.owner === 'unfiled' || g.owner === 'ci') && g.cpu >= 0.5 && g.started_at != null).map(g => ({
  kind: 'work', key: g.key, person: g.owner === 'ci' ? CI : g.login?.person ?? null, title: g.title, icon: g.owner === 'ci' ? 'running' : 'look', edge: null, href: '#work', fact: soFar(g.started_at, now),
  words: [g.owner === 'ci' ? 'CI' : 'Unfiled work', g.title, g.login?.person], ...running(g.started_at, now, g.owner === 'ci' ? 'run' : 'late'),
}));

/** All that stands on the axis of one machine. A mark that belongs to a job is that job. */
export function machineBars({ mark, yields = false, jobs, work = null, free = null, now }) {
  const own = mark && !jobs.some(j => j.id === mark.job) ? markBar(mark, now, yields) : null;
  return [...(own ? [own] : []), ...jobs.map(j => jobBar(j, now, startOf(j, jobs, free))), ...workBars(work, now)];
}

/* ---- the places ---- */

const px = n => Math.round(n * 10) / 10;
/** Sizes in pixels at the normal text size. The pill has smaller letters than the title. */
export const SIZE = { pad: 6, icon: 12, between: 5, near: 6, fact: 12, pill: 12, letter: 0.88, far: 10 };

/** The parts of a label that fit into `room`: the fact goes first, then the title is cut, then it goes, then the person. */
function compose(bar, room, measure, k) {
  const ci = bar.person === CI, short = ci ? CI : initials(bar.person), full = ci ? CI : bar.person && bar.person !== 'unknown' ? bar.person : '?';
  const pill = text => measure(text) * SIZE.letter + SIZE.pill * k, icon = SIZE.icon * k, gap = SIZE.between * k, factWide = bar.fact ? SIZE.fact * k + measure(bar.fact) : 0;
  const form = (person, title, fact) => ({
    icon: bar.icon, pill: person, title, fact, pillWidth: person ? pill(person) : 0,
    width: icon + (person ? gap + pill(person) : 0) + (title ? gap + measure(title) : 0) + (fact ? factWide : 0),
  });
  for (const [person, fact] of [[full, bar.fact], [short, bar.fact], [short, null]]) {
    const all = form(person, bar.title, fact);
    if (all.width <= room) return all;
  }
  const bare = form(short, null, null), cut = fit(bar.title, room - bare.width - gap, measure);
  if (cut.length > 4) return form(short, cut, null);
  return bare.width <= room ? bare : icon <= room ? form(null, null, null) : null;
}

// The letters on a bar have the color that one can read on its fill. All other fills are pale.
const TONES = { run: 'on-run', late: 'on-late', alone: 'on-alone' };
/** The stretches of a bar on which letters have one color. */
export function tones(pieces) {
  const out = [];
  for (const { x, w, look } of pieces) {
    const tone = TONES[look] || 'on-pale', last = out.at(-1);
    if (last?.tone === tone) last.to = x + w; else out.push({ tone, from: last ? last.to : x, to: x + w });
  }
  return out;
}

const letters = form => form ? 1 + (form.pill ? 2 : 0) + (form.title?.length ?? 0) : 0;
/** A title that says enough to stay on its bar. */
const enough = (form, bar) => Boolean(form?.title) && (form.title === bar.title || form.title.length > 12);

/**
 * The place of each bar: row, pieces in pixels, and its label, `in` the bar or beside it. Running jobs get the
 * first rows, so that the limit on rows hides them last. A bar that is over never takes a row for its label.
 */
export function layoutBars(bars, { from, to, now, width, measure, scale: k = 1, maxRows = Infinity }) {
  // A bar that goes on beyond the view has no edge there. A mark can last without an end.
  const x = t => px(Math.min(width + 4, Math.max(-4, (Math.min(2 * to - from, Math.max(2 * from - to, t)) - from) / (to - from) * width)));
  const near = SIZE.near * k, far = SIZE.far * k, pad = SIZE.pad * k, rows = [], placed = [];
  let hidden = 0;
  for (const bar of bars.toSorted((a, b) => a.order - b.order || a.start - b.start)) {
    const pieces = bar.parts.filter(p => p.to >= from && p.from <= to).map(p => ({ x: x(p.from), w: Math.max(2, px(x(p.to) - x(p.from) - (p.look === 'done' ? 1 : 0))), look: p.look }));
    if (bar.stub != null && bar.stub <= to && bar.stub >= from) pieces.push({ x: x(bar.stub) + 3, w: 16 * k, look: 'stub' });
    if (bar.open && now < to) pieces.push({ x: x(Math.max(now, from)), w: px(width - x(Math.max(now, from))), look: 'open' });
    if (!pieces.length) continue;
    const x0 = pieces[0].x, last = pieces.at(-1), x1 = last.x + last.w, left = Math.max(0, x0), right = Math.min(width, x1), ended = bar.order === 2;
    const inside = compose(bar, right - left - 2 * pad, measure, k) || (right - left >= (SIZE.icon + 4) * k ? compose(bar, SIZE.icon * k, measure, k) : null);
    let side = 'in', label = inside, a = x0, b = x1;
    if (!ended && !enough(inside, bar)) {
      const room = { right: width - right - near, left: left - near }, at = where => compose(bar, Math.min(190 * k, room[where]), measure, k);
      const where = enough(at('right'), bar) || letters(at('right')) >= letters(at('left')) ? 'right' : 'left', beside = at(where);
      if (letters(beside) > letters(inside)) {
        side = where;
        label = beside;
        if (side === 'right') b = right + near + label.width + far; else a = left - near - label.width - far;
      }
    }
    let row = rows.findIndex(r => r.every(o => b <= o.a + 1 || a >= o.b - 1));
    if (row < 0) {
      if (rows.length >= maxRows) { hidden++; continue; }
      row = rows.push([]) - 1;
    }
    // After its end, the color of the bar changes there, and that is enough.
    const cap = bar.cap && bar.cap.at >= Math.max(from, now) && bar.cap.at <= to ? { x: x(bar.cap.at), kind: bar.cap.kind } : null;
    const place = { ...bar, row, pieces, cap, x0, x1, left, right, side, label, a, b };
    rows[row].push(place);
    placed.push(place);
  }
  for (const row of rows) {
    row.sort((p, q) => p.a - q.a);
    row.forEach((p, i) => {
      if (p.order !== 2 || enough(p.label, p)) return;
      const beside = compose(p, (row[i + 1] ? row[i + 1].a - far : width) - p.right - near, measure, k);
      if (letters(beside) > letters(p.label)) Object.assign(p, { label: beside, side: 'right' });
    });
  }
  const finish = ({ a, b, left, right, side, label, ...p }) => {
    if (!label) return { ...p, label };
    const at = side === 'right' ? right + near : side === 'left' ? left - near - label.width : left + Math.min(pad, (right - left - label.width) / 2);
    let factAt = null;
    if (label.fact && side === 'in') {
      // The time stands at the right end, but not across two fills.
      const long = measure(label.fact), free = at + label.width - long, whole = tones(p.pieces).map(t => [Math.max(t.from + pad, free), Math.min(t.to, right) - pad]).filter(([from, to]) => to - from >= long);
      factAt = px(whole.length ? whole.at(-1)[1] : right - pad);
    }
    return { ...p, label: { ...label, side, x: px(at), width: px(label.width), factAt } };
  };
  return { bars: placed.map(finish), rows: rows.length, hidden };
}
