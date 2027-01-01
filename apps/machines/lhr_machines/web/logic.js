// The rules of the site without the document: times, words, the time axis, the places of bars.

const TZ = 'America/Chicago';
const HOUR = 3600, DAY = 86400;
export const ACTIVE = ['queued', 'starting', 'running', 'paused'];
export const active = job => ACTIVE.includes(job.state);

/* ---- time, always in Austin ---- */

const FORMAT = new Intl.DateTimeFormat('en-US', {
  timeZone: TZ, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric',
  hour: '2-digit', minute: '2-digit', second: '2-digit',
});
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

const known = new Map();
/** The Austin calendar and clock at a time. The month counts from 0. A page asks for the same times again and again. */
function austin(t) {
  if (known.size > 5000) known.clear();
  if (!known.has(t)) {
    const p = {};
    for (const { type, value } of FORMAT.formatToParts(new Date(t * 1000))) p[type] = +value;
    known.set(t, { ...p, month: p.month - 1 });
  }
  return known.get(t);
}

/** Seconds that Austin is ahead of UTC at a time. It is negative. */
function offset(t) {
  const a = austin(t);
  return Date.UTC(a.year, a.month, a.day, a.hour, a.minute, a.second) / 1000 - Math.floor(t);
}

/** The time at which the Austin clock shows `local`, which counts seconds as if it were UTC. */
function fromLocal(local) {
  return local - offset(local - offset(local));
}

const midnight = t => {
  const a = austin(t);
  return Date.UTC(a.year, a.month, a.day) / 1000;
};

/** `2026-12-28T06:12`, as in an address and in a date field. */
export function toField(t) {
  const a = austin(t), two = n => String(n).padStart(2, '0');
  return `${a.year}-${two(a.month + 1)}-${two(a.day)}T${two(a.hour)}:${two(a.minute)}`;
}

export function fromField(text) {
  const m = /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)$/.exec(text || '');
  return m ? fromLocal(Date.UTC(+m[1], m[2] - 1, +m[3], +m[4], +m[5]) / 1000) : null;
}

/** `12:17 PM`, with a space that does not break a line. */
export function clock(t) {
  const { hour, minute } = austin(t);
  return `${hour % 12 || 12}:${String(minute).padStart(2, '0')}\u00a0${hour < 12 ? 'AM' : 'PM'}`;
}
const shortClock = t => clock(t).replace(':00', '');

/** `Jan 4`. The year stands there only when half a year or more lies between. */
export function date(t, now) {
  const a = austin(t);
  return `${MONTHS[a.month]} ${a.day}${Math.abs(t - now) < 183 * DAY ? '' : `, ${a.year}`}`;
}
const sameDay = (a, b) => midnight(a) === midnight(b);

/** A moment: the clock on the same day, the date and the clock for a week, then the date. */
export function when(t, now) {
  if (t == null) return 'unknown';
  if (sameDay(t, now)) return clock(t);
  return Math.abs(t - now) < 7 * DAY ? `${date(t, now)}, ${clock(t)}` : date(t, now);
}

/** A moment that a person chose, such as `Jan 4, 6 PM`. */
export const chosen = (t, now) => sameDay(t, now) ? shortClock(t) : `${date(t, now)}, ${shortClock(t)}`;

export function range(low, high, now) {
  const a = clock(low), b = clock(high), day = sameDay(low, now) ? '' : `${date(low, now)}, `;
  if (!sameDay(low, high)) return `${day}${a} to ${date(high, now)}, ${b}`;
  if (a === b) return day + a;
  return `${day}${a.slice(-2) === b.slice(-2) ? a.slice(0, -3) : a} to ${b}`;
}

export function duration(s) {
  if (s == null) return 'unknown';
  s = Math.max(0, s);
  if (s < 60) return `${Math.round(s)} s`;
  const min = Math.floor(s / 60), hours = Math.floor(min / 60), days = Math.floor(hours / 24);
  if (min < 10 && s % 60 >= 1) return `${min} min ${Math.floor(s % 60)} s`;
  if (min < 60) return `${min} min`;
  if (days < 1) return `${hours} h ${String(min % 60).padStart(2, '0')} min`;
  return `${plural(days, 'day')} ${hours % 24} h`;
}

/** The first words of a text that is too long for a list. The page of the job has all of it. */
export const short = (text, letters) => text.length > letters ? `${text.slice(0, letters).trimEnd()}…` : text;
export const sentence = text => `${text[0].toUpperCase()}${text.slice(1)}`;

/* ---- amounts ---- */

const one = n => String(Math.round(n * 10) / 10);
export const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
/** Threads in a glance: `40`, `6.2`. A chart's readout uses `exact`. */
export const threads = n => n == null ? 'unknown' : n >= 10 ? String(Math.round(n)) : one(n);
export const exact = n => n == null ? 'unknown' : n.toFixed(1);
export const percent = n => n == null ? 'unknown' : `${Math.round(n)}%`;
export const degrees = n => n == null ? 'unknown' : `${Math.round(n)} °C`;
export const cpuTime = s => s == null ? 'unknown' : s < HOUR ? `${threads(s / 60)} CPU minutes` : `${threads(s / HOUR)} CPU hours`;

const UNITS = [[1e12, 'TB'], [1e9, 'GB'], [1e6, 'MB'], [1e3, 'kB'], [1, 'B']];
const unitOf = n => UNITS.find(([size]) => n >= size) || UNITS.at(-1);
const scaled = (n, size) => n / size >= 10 ? String(Math.round(n / size)) : one(n / size);
export function bytes(n) {
  if (n == null) return 'unknown';
  const [size, unit] = unitOf(n);
  return `${scaled(n, size)} ${unit}`;
}
/** `34 of 60 GB`, or `511 GB of 1.8 TB` when the units differ. */
export function bytesOf(used, total) {
  if (used == null || total == null) return bytes(used);
  const [size, unit] = unitOf(total);
  return used === 0 || unitOf(used)[1] === unit ? `${scaled(used, size)} of ${bytes(total)}` : `${bytes(used)} of ${bytes(total)}`;
}

/* ---- what a job says about itself ---- */

/** When a job ends, with where that comes from. `late` is true after its end. */
export function endText(job, now) {
  const { kind, low, high, basis } = job.end;
  if (!active(job)) return { text: when(job.ended_at, now), note: null, late: false };
  if (kind === 'indefinite') {
    const note = [high != null && `asked again ${date(high, now)}`, basis].filter(Boolean).join(', ');
    return { text: 'no end', note: note || null, late: false };
  }
  if (high == null) return { text: 'unknown', note: null, late: false };
  if (kind === 'estimate') return { text: range(low ?? high, high, now), note: basis ? `from ${basis}` : null, late: high < now };
  const late = high < now;
  const text = kind === 'approximate' ? `about ${sameDay(high, now) ? shortClock(high) : date(high, now)}` : chosen(high, now);
  return { text, note: late ? `${duration(now - high)} ago, still running` : 'set by the owner', late };
}

const NOTES = {
  stalled: ['stalled', true, 'No output and nearly no CPU time for 15 minutes or more.'],
  past_end: ['past its end', true, null],
  disturbed: ['disturbed', true, 'Other work ran on the machine, although the job asked to be alone.'],
  skipped_line: ['skipped the line', false, null],
  adopted: ['filed after its start', false, null],
  gave_way: ['gave way', false, 'It was stopped, because a person needed the computer. It waits again.'],
};
/** A note that this site does not know yet is shown as it is. */
export const notesOf = job => job.notes.map(key => {
  const [word, look, text] = Object.hasOwn(NOTES, key) ? NOTES[key] : [key.replaceAll('_', ' '), false, null];
  return { key, word, look, text };
});

export const hasFailure = job => job.state === 'failed' || job.state === 'lost' || (job.units?.failed || 0) > 0;

/** Who stopped or paused the job, if that explains the state that it is in. */
export function lastAction(job) {
  const what = { stopped: 'stop', paused: 'pause' }[job.state];
  return job.actions.findLast(a => a.what === what) || null;
}

/** Seconds between two times, or null if one of them is unknown. */
export const between = (from, to) => from == null || to == null ? null : to - from;
/** How long a job has run, or ran. */
export const runTime = (job, now) => between(job.started_at, active(job) ? now : job.ended_at);

/** Why a job is in its state, in one line, or null. */
export function reasonOf(job) {
  const a = lastAction(job);
  if (a) return `by ${a.person}: ${a.reason}`;
  return job.reason;
}

/** What filed the job and for which issue: `Claude Code, tire agent, #577`. */
export const filer = job => [job.tool, job.agent && `${job.agent} agent`, job.refs.join(' ')].filter(Boolean).join(', ');

/* ---- what a machine says about itself ---- */

/** When a person can have a computer that gives way to people. Team jobs on it do not count. */
export function freeForPeople(m, now) {
  if (m.mark.state === 'reserved') return `when ${m.mark.person || 'somebody'} is off`;
  if (m.mark.state !== 'open') return freeText(m.free, now);
  return peopleUse(m) ? 'unknown, programs of people run on it' : 'now, team jobs give way to you';
}

/** When the next job can start. */
export function freeText({ low, high, text }, now) {
  if (low == null) return text || 'unknown';
  if (low <= now) return text && text !== 'now' ? `now, ${text}` : 'now';
  return [range(low, high ?? low, now), text].filter(Boolean).join(', ');
}

const MARKS = { unknown: 'Unknown', open: 'Open', reserved: 'Reserved', exclusive: 'Exclusive', paused: 'Queue paused', closed: 'Closed' };
const PLACES = { slack: 'claimed in #beam-machine', computer: 'claimed at the computer', site: 'claimed on this site' };
/**
 * What a person declared about a machine. A machine that `yields` has people who sit at it: they
 * claim it, and nobody asks them for an end.
 */
export function markText(mark, now, yields = false) {
  const claim = yields && mark.state === 'reserved';
  const end = mark.until_kind === 'indefinite' ? 'no end given'
    : mark.until_at == null ? (claim ? null : 'end unknown')
      : `until ${mark.until_kind === 'approximate' ? 'about ' : ''}${chosen(mark.until_at, now)}`;
  return {
    word: claim ? 'Claimed' : MARKS[mark.state], why: (claim && PLACES[mark.via]) || mark.reason, end,
    since: mark.from_at == null ? null : `since ${when(mark.from_at, now)}`,
  };
}

/** The marks that held a machine, newest first, each with its real end. `marks` has the newest first. */
export const pastMarks = marks => marks.map((mark, i) => ({ mark, holds: i === 0, ended: marks[i - 1]?.from_at ?? null, timedOut: marks[i - 1]?.via === 'timeout' }))
  .filter(({ mark }) => mark.state !== 'open');

/** Somebody works on the computer, as its load shows. The limit is the one of the computer itself. */
const peopleUse = m => m.collector === 'ok' && m.sample?.cpu.by_owner.unfiled > 4;

/**
 * Who has a computer that people sit at, and what the reader can do: `claim` it, `release` it or nothing.
 * `names` are the names of the reader, `jobs` is the number of team jobs that run on it.
 */
export function holding(m, names, jobs, now) {
  const { mark } = m, text = markText(mark, now, true), has = [text.since, text.why, text.end].filter(Boolean).join(', ');
  if (mark.state === 'reserved') {
    // Two people can claim it together in Slack: `Ada Park and Ben Ortiz`.
    const people = mark.person?.split(' and ') || [], mine = people.some(p => names.includes(p)), alone = people.length < 2;
    return {
      who: mine && alone ? 'You' : mark.person || 'Somebody', text: ` ${alone && !mine ? 'has' : 'have'} it ${has}.`, action: mine ? 'release' : null,
      note: mine ? 'Team jobs may start when nobody has touched it for a minute.' : 'To use it, ask in #beam-machine.',
    };
  }
  // An exclusive job gives way to a person, as each other job. What a person declared does not.
  if (mark.state === 'closed' || (mark.state === 'exclusive' && !mark.job)) return { who: 'Nobody', text: ` may use it now. ${[mark.person, mark.reason].filter(Boolean).join(': ')}, ${text.end}.`, action: null, note: null };
  const used = peopleUse(m);
  const last = mark.via === 'timeout' ? ` ${mark.person ? `The claim of ${mark.person}` : 'The last claim'} timed out at ${when(mark.from_at, now)}.` : '';
  return {
    who: 'Nobody', action: 'claim',
    note: used ? 'Somebody may work on it, so ask in #beam-machine first.' : 'Team jobs on it stop within a minute, and #beam-machine shows your name.',
    text: ` has claimed it${used ? ', but programs of people run on it' : jobs ? `. ${plural(jobs, 'team job')} ${jobs === 1 ? 'runs' : 'run'} on it` : ''}.${last}`,
  };
}

/** The names of the reader. Without one, the server takes the email before the `@`. */
export const namesOf = me => me?.names?.length ? me.names : [me?.person || me?.email?.split('@')[0]].filter(Boolean);

/** The newer of two marks: what the server says, and what the reader did a moment ago. */
export const newerMark = (server, own) => own && own.from_at > (server.from_at ?? 0) ? own : server;

/** What the machine does now, as measured, or why nobody knows. */
export function measuredText(m, now) {
  if (m.online === false) return { text: `Offline since ${when(m.last_seen_at, now)}`, look: false };
  if (m.collector === 'silent') return { text: `No data since ${when(m.sample?.at ?? m.last_seen_at, now)}`, look: true };
  if (m.collector === 'none') return { text: m.online ? 'Online, not measured' : 'Unknown if it is online', look: false };
  return { text: { idle: 'Idle', busy: 'Busy', full: 'Full' }[m.measured] || 'Load unknown', look: false };
}

/** One entry for each CPU thread: the owner of a busy one, '' for a free one. */
export function threadCells(total, byOwner) {
  const owners = ['filed', 'ci', 'unfiled', 'system'].map(name => {
    const n = Math.min(total, byOwner[name] ?? 0);
    return { name, n, cells: Math.floor(n) };
  });
  const sum = key => owners.reduce((s, o) => s + o[key], 0);
  // The owners with the largest remainders get the cells that are left. So the cells and the number agree.
  const rest = [...owners].sort((a, b) => (b.n - b.cells) - (a.n - a.cells));
  for (let i = 0, left = Math.round(sum('n')) - sum('cells'); i < left; i++) rest[i].cells++;
  const busy = owners.flatMap(o => Array(o.cells).fill(o.name)).slice(0, total);
  return [...busy, ...Array(total - busy.length).fill('')];
}

export const fullestDisk = disks => disks.filter(d => between(d.used, d.total) != null).sort((a, b) => (a.total - a.used) - (b.total - b.used))[0] || null;
export function hottest(sample) {
  const known = Object.values(sample?.temps || {}).filter(t => t != null);
  return known.length ? Math.max(...known) : null;
}

/* ---- the time axis ---- */

const STEPS = [60, 300, 600, 900, 1800, HOUR, 2 * HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR, DAY, 2 * DAY, 7 * DAY, 14 * DAY];

/** Round Austin times from `from` to `to`, at least `gap` pixels apart. */
export function ticks(from, to, width, gap) {
  // In a window without a width, no two times have room.
  if (width <= 0) return [];
  const month = 28 * DAY, step = STEPS.find(s => s / (to - from) * width >= gap) || Math.ceil((to - from) / width * gap / month) * month, out = [];
  for (let local = Math.ceil((from + offset(from)) / step) * step; ; local += step) {
    const t = fromLocal(local);
    if (t > to) return out;
    const a = austin(t);
    if (t >= from) out.push({ t, text: a.hour === 0 && a.minute === 0 ? `${MONTHS[a.month]} ${a.day}` : shortClock(t) });
  }
}

/* ---- load ---- */

export const OWNERS = ['system', 'filed', 'ci', 'unfiled']; // from the bottom of the chart
/** The load of each owner, null where it is unknown. Without any of them, no data came. */
const owners = valueOf => OWNERS.every(o => valueOf(o) == null) ? null : Object.fromEntries(OWNERS.map(o => [o, valueOf(o) == null ? null : Math.max(0, valueOf(o))]));

/** The points of a chart: a time span and the threads of each owner, or null where no data came. */
export const sparkPoints = (spark, now) => spark.points.map((p, i) => ({
  from: spark.from_at + i * spark.step, to: Math.min(now, spark.from_at + (i + 1) * spark.step),
  owners: owners(o => p?.[o]),
}));

export const loadPoints = load => load.t.map((t, i) => ({
  from: t, to: Math.min(t + load.step, load.to), busy: load.busy[i], most: load.busy_max?.[i],
  owners: load.busy[i] == null ? null : owners(o => load.by_owner[o][i]),
  jobs: Object.entries(load.by_job).map(([id, v]) => [id, v[i]]).filter(([, v]) => v > 0),
  memory: load.memory[i], gpu: load.gpu[i], temp: load.temp[i],
})).filter(p => p.from != null);

/** The load of one job and, on top of it, the other work on the machine at that time. */
export const jobPoints = (load, id) => loadPoints(load).map(p => {
  const own = p.jobs.find(([job]) => job === id)?.[1] ?? 0;
  return { ...p, owners: p.owners && { own, other: p.owners.filed == null ? null : Math.max(0, p.owners.filed + (p.owners.ci ?? 0) - own), unfiled: p.owners.unfiled, system: p.owners.system } };
});

export const pointAt = (points, t) => points.find(p => p.from <= t && t < p.to) || null;

const px = n => Math.round(n * 10) / 10;

/** One stepped area for each name, each on top of the one before. A gap in the data stays a gap. */
export function stack(points, names, x, y) {
  const paths = Object.fromEntries(names.map(n => [n, '']));
  for (const p of points) {
    if (!p.owners) continue;
    let base = 0;
    for (const n of names) {
      const v = p.owners[n];
      if (v > 0) paths[n] += `M${px(x(p.from))} ${px(y(base))}V${px(y(base + v))}H${px(x(p.to))}V${px(y(base))}Z`;
      base += v;
    }
  }
  return paths;
}

/** A line through one value of each point, broken where the value is unknown. */
export function line(points, valueOf, x, y) {
  let d = '', pen = 'M';
  for (const p of points) {
    const v = valueOf(p);
    if (v != null) d += `${pen}${px(x((p.from + p.to) / 2))} ${px(y(v))}`;
    pen = v == null ? 'M' : 'L';
  }
  return d;
}

/* ---- job bars ---- */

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
  const ended = !active(job), last = ended ? job.ended_at : now, look = ended ? 'done' : job.unfiled ? 'late' : 'run';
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

/** As much of the text as fits, with a mark where it was cut. Empty if fewer than 3 letters fit. */
export function fit(text, room, measure) {
  if (measure(text) <= room) return text;
  let low = 0, high = text.length;
  while (low < high) {
    const mid = Math.ceil((low + high) / 2);
    if (measure(`${text.slice(0, mid).trimEnd()}…`) <= room) low = mid; else high = mid - 1;
  }
  return low >= 3 ? `${text.slice(0, low).trimEnd()}…` : '';
}

const ORDER = { starting: 0, running: 0, paused: 0, queued: 1 };
const order = job => ORDER[job.state] ?? 2;
const FIRM = ['done', 'run', 'late', 'hold'];

/**
 * The place of each job bar: row, pieces in pixels, and a label where there is room.
 * Running jobs get the first rows, so that the limit on rows hides them last.
 */
export function layoutBars(jobs, { from, to, now, width, free, measure, scale = 1, maxRows = Infinity }) {
  const x = t => px(Math.min(width, Math.max(0, (t - from) / (to - from) * width)));
  const pad = 7 * scale, icon = 15 * scale, rows = [], bars = [];
  let hidden = 0;
  const sorted = jobs.toSorted((a, b) => order(a) - order(b) || (a.started_at ?? a.filed_at) - (b.started_at ?? b.filed_at));
  for (const job of sorted) {
    const seg = segments(job, now, startOf(job, jobs, free));
    const pieces = seg.parts.filter(p => p.to >= from && p.from <= to)
      .map(({ from: a, to: b, look }) => ({ x: x(a), w: Math.max(2, px(x(b) - x(a) - (look === 'done' ? 1 : 0))), look }));
    if (seg.stub != null && seg.stub <= to) pieces.push({ x: x(seg.stub) + 3, w: 16 * scale, look: 'stub' });
    if (seg.open && now < to) pieces.push({ x: x(now), w: px(width - x(now)), look: 'open' });
    if (!pieces.length) continue;
    const x0 = pieces[0].x, last = pieces.at(-1), x1 = last.x + last.w;
    const firm = pieces.filter(p => FIRM.includes(p.look)).sort((a, b) => b.w - a.w)[0];
    const icons = icon * ((job.needs.exclusive ? 1 : 0) + (['failed', 'lost', 'paused'].includes(job.state) ? 1 : 0));
    // A label stands on the widest solid part, or behind the bar if it gets more room there.
    const ended = !active(job), number = job.unfiled ? 'Unfiled' : job.id.startsWith(`${job.machine}-`) ? job.id.slice(job.machine.length + 1) : job.id;
    const beyond = ended ? '' : job.end.kind === 'indefinite' ? ', no end' : job.end.high > to ? `, ${job.end.kind === 'approximate' ? 'until about' : 'until'} ${date(job.end.high, now)}` : '';
    const full = `${number} ${job.title}${beyond}`;
    const within = (firm ? firm.w : 0) - 2 * pad - icons, behind = width - x1 - pad - icons;
    const inside = firm && (ended || measure(full) <= within || within >= behind);
    const room = inside ? within : behind, long = fit(full, room, measure);
    let label = null;
    if (long.length > number.length + 3) label = { x: (inside ? firm.x : x1) + pad, text: long, on: inside ? firm.look : null };
    else if (measure(number) <= room + (inside ? pad : 0)) label = { x: (inside ? firm.x + Math.min(pad, (firm.w - icons - measure(number)) / 2) : x1 + pad), text: number, on: inside ? firm.look : null };
    else if (icons && room >= 0) label = { x: (inside ? firm.x : x1) + pad, text: '', on: inside ? firm.look : null };
    // A waiting job at the right edge has room on its own bar only.
    else if (!inside && x1 - x0 >= measure(number) + icons + 2 * pad) label = { x: x0 + pad, text: number, on: 'plate' };
    const end = label && !label.on ? label.x + icons + measure(label.text) + 4 * scale : x1;
    let row = rows.findIndex(r => r.every(([a, b]) => end <= a + 1 || x0 >= b - 1));
    if (row < 0) {
      if (rows.length >= maxRows) { hidden++; continue; }
      row = rows.push([]) - 1;
    }
    rows[row].push([x0, end]);
    const cap = seg.cap && seg.cap.at >= from && seg.cap.at <= to ? { x: x(seg.cap.at), kind: seg.cap.kind } : null;
    bars.push({ job, row, pieces, label, cap, x0, x1 });
  }
  return { bars, rows: rows.length, hidden };
}

/** An owner of load, in the words of a machine. At a computer that people sit at, other programs are their own work. */
export const ownerAt = (owner, yields) => yields && owner === 'unfiled' ? 'people' : owner;

/** Work that nobody filed, as a bar between the jobs. A login that does nothing gets no bar. */
export const unfiledBars = work => (work?.groups || []).filter(g => g.owner === 'unfiled' && g.cpu >= 0.5 && g.started_at != null).map(g => ({
  id: g.key, machine: work.machine, title: g.title, unfiled: true, state: 'running', person: null, started_at: g.started_at, ended_at: null,
  end: { kind: 'unknown', low: null, high: null, basis: null }, notes: [], actions: [], after: [], needs: {}, units: null,
}));

/* ---- the runs of one job ---- */

/** Put each run on the place that became free last. So a run follows the run that made room for it. */
export function placeRuns(items, end) {
  const ends = [], start = i => i.started_at ?? i.ended_at;
  const runs = items.filter(i => start(i) != null).sort((a, b) => start(a) - start(b)).map(item => {
    const from = start(item), to = Math.max(from, item.ended_at ?? end);
    let place = -1;
    ends.forEach((e, i) => { if (e <= from && (place < 0 || e > ends[place])) place = i; });
    if (place < 0) place = ends.length;
    ends[place] = to;
    return { item, place, from, to };
  });
  return { runs, places: ends.length };
}

/**
 * How a run or a step ended: `running`, `passed`, `exit 1`, or `cut off` when the job ended first.
 * Some jobs print no exit codes. Then an ended run is only `ended`.
 */
export function outcome(part, all, jobActive) {
  if (part.ended_at == null) return jobActive ? 'running' : 'cut off';
  if (part.exit_code == null) return all.some(p => p.exit_code != null) && !jobActive ? 'cut off' : 'ended';
  return part.exit_code === 0 ? 'passed' : `exit ${part.exit_code}`;
}

/** The names without the words that all of them start with. */
export function shortNames(names) {
  if (names.length < 2) return names;
  let common = names[0];
  for (const n of names) while (!n.startsWith(common)) common = common.slice(0, -1);
  const cut = Math.max(...[...' /-_'].map(c => common.lastIndexOf(c))) + 1;
  return names.map(n => n.slice(cut));
}

/** The commands for a person to copy. Nothing that a shell would run comes from the record. */
export function shellCommands(job) {
  const safe = text => /^[\w~./-]+$/.test(text || '');
  if (!safe(job.id)) return [];
  const mine = active(job) ? [`lhr wait ${job.id}`, `lhr log ${job.id} -f`, `lhr stop ${job.id} --why "REASON"`] : [`lhr log ${job.id}`];
  return [...mine, ...(safe(job.machine) && safe(job.out) ? [`ssh ${job.machine} ls ${job.out}`] : [])];
}

/** The new end of a log. We get the last part of a long log, so its start moves. Null if the texts do not overlap. */
export function logMore(old, text) {
  if (!old) return null;
  const at = text.startsWith(old) ? 0 : old.indexOf(text.slice(0, 200));
  return at >= 0 && text.startsWith(old.slice(at)) ? text.slice(old.length - at) : null;
}

/* ---- the list of jobs and its address ---- */

/** A name from an address, if the table has it. */
const pick = (table, name, other) => Object.hasOwn(table, name) ? name : other;

export const SPANS = { '24h': ['Last 24 hours', DAY], '7d': ['Last 7 days', 7 * DAY], '30d': ['Last 30 days', 30 * DAY] };
const FILTERS = ['state', 'person', 'machine', 'time', 'from', 'to', 'q', 'sort'];

export function readFilters(search) {
  const p = new URLSearchParams(search);
  return Object.fromEntries(FILTERS.map(k => [k, p.get(k)?.trim()]).filter(([, v]) => v));
}

export function jobsPath(filters) {
  const p = new URLSearchParams(FILTERS.filter(k => filters[k]).map(k => [k, filters[k]]));
  // A colon may stand in an address, and `18:00` is easier to read than `18%3A00`.
  return p.size ? `/jobs?${p.toString().replaceAll('%3A', ':')}` : '/jobs';
}

/** The saved views. Each one is a list of filters, so its address shows the same jobs to everybody. */
export function views(person, now) {
  const local = midnight(now), night = { from: toField(fromLocal(local - 6 * HOUR)), to: toField(fromLocal(local + 9 * HOUR)) };
  return [['All', {}], ['Running', { state: 'active' }], ['With failures', { state: 'failures' }],
    ...(person ? [['Mine, last night', { person, ...night }]] : [])];
}

/** The query for the server. It does not know failed runs, so the site picks those jobs itself. */
export function jobsQuery(f, now, limit, before = null) {
  const p = new URLSearchParams({ limit });
  if (f.state === 'active') p.set('state', ACTIVE.join());
  else if (f.state && f.state !== 'failures') p.set('state', f.state);
  for (const k of ['person', 'machine', 'q']) if (f[k]) p.set(k, f[k]);
  const span = pick(SPANS, f.time, null), from = span ? now - SPANS[span][1] : fromField(f.from), to = fromField(f.to);
  if (from != null) p.set('from', Math.floor(from));
  if (to != null) p.set('to', Math.floor(to));
  if (before != null) p.set('before', before);
  return p.toString();
}

const SORTS = {
  state: j => [...ACTIVE, 'failed', 'lost', 'stopped', 'finished'].indexOf(j.state),
  number: j => `${j.machine} ${j.id.split('-').at(-1).padStart(9)}`,
  job: j => j.title.toLowerCase(),
  who: j => j.person.toLowerCase(),
  started: j => j.started_at ?? Infinity,
  time: (j, now) => j.started_at == null ? -1 : (j.ended_at ?? now) - j.started_at,
  ends: j => j.ended_at ?? j.end.high ?? Infinity,
  runs: j => j.units?.failed ? 1e6 + j.units.failed : j.units?.done ?? -1,
  memory: j => j.used.memory_peak ?? -1,
};
/** `-time` puts the longest first. Without a sort: what runs, what waits, then the newest. */
export function sortJobs(jobs, sort, now) {
  const newest = (a, b) => (b.started_at ?? b.filed_at) - (a.started_at ?? a.filed_at);
  const key = SORTS[pick(SORTS, sort?.replace('-', ''), '')], sign = sort?.startsWith('-') ? -1 : 1;
  const compare = (a, b) => a < b ? -1 : a > b ? 1 : 0;
  return jobs.toSorted((a, b) => (key ? sign * compare(key(a, now), key(b, now)) : order(a) - order(b)) || newest(a, b));
}

/** The first page again, and the older jobs that were loaded before. */
export function mergeJobs(fresh, loaded) {
  const ids = new Set(fresh.map(j => j.id)), oldest = Math.min(...fresh.map(j => j.filed_at ?? Infinity));
  return [...fresh, ...loaded.filter(j => !ids.has(j.id) && (j.filed_at ?? 0) <= oldest)];
}

/* ---- the time that a page shows ---- */

export const RANGES = { '1h': ['1 h', HOUR], '24h': ['24 h', DAY], '7d': ['7 days', 7 * DAY], '30d': ['30 days', 30 * DAY] };
const SHORTEST = 600;

/** The time of a machine page. A live range ends a little after now, so that the estimates show. */
export function readRange(search, now) {
  const p = new URLSearchParams(search), from = fromField(p.get('from')), to = fromField(p.get('to'));
  if (from < to && from != null) return { from, to: Math.max(to, from + SHORTEST), name: null };
  const name = pick(RANGES, p.get('range'), '24h'), span = RANGES[name][1];
  return { from: now - span, to: now + span / 10, name };
}

export const rangeQuery = (from, to) => `?from=${toField(from)}&to=${toField(to)}`;

export const PAST = { '3h': ['3 h', 3 * HOUR], '6h': ['6 h', 6 * HOUR], '12h': ['12 h', 12 * HOUR] };
/** The time of the first page: some hours back, and a third of that ahead. */
export function readPast(search, now) {
  const name = pick(PAST, new URLSearchParams(search).get('past'), '6h'), span = PAST[name][1];
  return { from: now - span, to: now + span / 3, name };
}
