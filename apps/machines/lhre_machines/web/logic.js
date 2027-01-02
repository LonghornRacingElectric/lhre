// The rules of the site without the document: times, words, the time axis, the places of bars.

const TZ = 'America/Chicago';
export const HOUR = 3600, DAY = 86400;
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
export function fromLocal(local) {
  return local - offset(local - offset(local));
}

/** The start of the Austin day of a time, counted as if it were UTC. */
export const midnight = t => {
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
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
export const weekday = t => WEEKDAYS[new Date(midnight(t) * 1000).getUTCDay()];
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

// 1 GB is 1024 MB here, as in `free -h` and `df -h` on the machines. So 64 billion bytes are the 60 GB that people know.
const UNITS = [[2 ** 40, 'TB'], [2 ** 30, 'GB'], [2 ** 20, 'MB'], [2 ** 10, 'kB'], [1, 'B']];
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

const MARKS = { unknown: 'Unknown', open: 'Open', reserved: 'Reserved', exclusive: 'Exclusive', paused: 'Queue paused', closed: 'Closed' };
export const PLACES = { slack: 'claimed in #beam-machine', computer: 'claimed at the computer', site: 'claimed on this site' };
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

/** A moment near the present, in few words: `2:10 AM`, `Mon 9 AM`, `Dec 4`. */
export function nearby(t, now) {
  const days = Math.abs(midnight(t) - midnight(now)) / DAY;
  return days < 1 ? shortClock(t) : days < 7 ? `${weekday(t)} ${shortClock(t)}` : date(t, now);
}
/** A time that we expect, without more digits than we know. */
const roughly = (t, now) => { const step = t - now > HOUR ? 900 : 300; return nearby(Math.round(t / step) * step, now); };

/**
 * Null if a job of a normal size, a quarter of the machine, could start now. Else how many jobs wait in front of
 * it, and when it could start, as far as the jobs say. Unfiled work never makes a job wait.
 */
export function nextFree(m, jobs, now) {
  const filed = jobs.filter(j => j.machine === m.name && active(j) && !j.needs.spare), running = filed.filter(j => j.state !== 'queued'), waiting = filed.length - running.length + (m.more ?? 0);
  const ends = j => j.end.high == null || j.end.high < now ? Infinity : ((j.end.kind === 'estimate' && j.end.low || j.end.high) + j.end.high) / 2, at = t => Number.isFinite(t) ? t : null;
  if (waiting) return { waiting, at: m.more ? null : at(Math.max(...filed.map(ends))) };
  let busy = running.reduce((sum, j) => sum + (j.needs.threads ?? 0), 0);
  const room = m.threads * 0.75;
  if (!m.threads || busy <= room) return null;
  for (const j of running.toSorted((a, b) => ends(a) - ends(b))) {
    busy -= j.needs.threads ?? 0;
    if (busy <= room) return { waiting, at: at(ends(j)) };
  }
}

/** If one may use a machine, and until when: an icon, words and a time. Who has it, and why, stands on its bar. */
export function statusOf(m, jobs, now) {
  const { mark } = m, since = t => t == null ? '' : ` since ${nearby(t, now)}`;
  if (m.online === false) return { icon: 'off', words: `Offline${since(m.last_seen_at)}` };
  const until = mark.until_at != null ? `until ${mark.until_kind === 'approximate' ? 'about ' : ''}${nearby(mark.until_at, now)}` : mark.until_kind === 'indefinite' || (m.yields && mark.state === 'reserved') ? 'no end' : 'end unknown';
  if (mark.state !== 'open') return { icon: mark.state, words: m.yields && mark.state === 'reserved' ? 'Claimed' : MARKS[mark.state], until: mark.state === 'unknown' ? null : /^(no|end)/.test(until) ? `, ${until}` : until };
  if (m.collector === 'silent') return { icon: 'look', words: `No data${since(m.sample?.at ?? m.last_seen_at)}` };
  const next = nextFree(m, jobs, now);
  if (!next) return { icon: 'open', words: 'Free now', until: m.caps?.ask ? ', but use it last' : null };
  if (next.at != null) return { icon: 'queued', words: 'Free', until: `about ${roughly(next.at, now)}` };
  return { icon: 'queued', words: 'Full', until: next.waiting ? `, ${plural(next.waiting, 'job')} wait${next.waiting === 1 ? 's' : ''}` : ', end unknown' };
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

const why = (sample, key) => (Object.hasOwn(sample.missing || {}, key) && sample.missing[key]) || 'unknown';
/** A reason where there is little room. A long one stands in the tooltip. */
const shortly = reason => reason.length <= 16 ? reason : 'unknown';
const byLoad = cards => cards.toSorted((a, b) => (b.util ?? -1) - (a.util ?? -1));
/** The card with the most load, because the others have room. */
export const busiest = sample => byLoad(sample?.gpu || [])[0] ?? null;

/** The load of the graphics, in few words, and of `all` cards. Each null value has its reason. */
export function gpuText(sample) {
  const say = card => card.util == null ? why(sample, 'gpu.util') : `${percent(card.util)}${card.util === 0 && card.temp == null && /\bsleeps\b/.test(why(sample, 'gpu.temp')) ? ', asleep' : ''}`;
  const cards = byLoad(sample.gpu);
  return cards.length ? { text: shortly(say(cards[0])), all: cards.map(c => `${c.name || 'GPU'}: ${say(c)}`).join(', ') } : { text: 'none', all: 'none' };
}

/** One card with all that we know of it, and why each other value is missing. */
export function cardText(card, sample) {
  const known = [card.util != null && percent(card.util), card.mem_used != null && bytesOf(card.mem_used, card.mem_total), card.temp != null && degrees(card.temp)].filter(Boolean);
  const reasons = new Map();
  for (const [key, word] of [['util', 'load'], ['mem_used', 'memory'], ['temp', 'temperature']]) if (card[key] == null) { const reason = why(sample, `gpu.${key}`); reasons.set(reason, [...(reasons.get(reason) || []), word]); }
  return { known: known.join(', '), missing: [...reasons].map(([reason, words]) => known.length ? `${words.join(' and ')}: ${reason}` : reason) };
}

const SENSORS = { cpu: 'CPU', gpu: 'GPU' };
/** The temperature of each sensor, or why there is none, the hottest first. */
export const temperatures = sample => Object.entries(sample?.temps || {}).sort(([, a], [, b]) => (b ?? -999) - (a ?? -999)).map(([key, t]) => ({ name: Object.hasOwn(SENSORS, key) ? SENSORS[key] : key, t, why: t == null ? why(sample, `temps.${key}`) : null }));
export function hottestText(sample) {
  const all = temperatures(sample), first = all[0];
  return { text: !first ? 'unknown' : first.t == null ? shortly(first.why) : `${degrees(first.t)} ${first.name}`, all: all.map(s => s.t == null ? `${s.name}: ${s.why}` : `${s.name} ${degrees(s.t)}`).join(', ') || 'unknown' };
}
export const pressureText = sample => sample.cpu.pressure == null ? why(sample, 'cpu.pressure') : `${percent(sample.cpu.pressure)} of the time`;

/* ---- the time axis ---- */

const STEPS = [60, 300, 600, 900, 1800, HOUR, 2 * HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR, DAY, 2 * DAY, 7 * DAY, 14 * DAY];

/** Round Austin times from `from` to `to`, at least `gap` pixels apart. Midnight is the start of a `day`, and says which one. */
export function ticks(from, to, width, gap) {
  // In a window without a width, no two times have room.
  if (width <= 0) return [];
  const month = 28 * DAY, step = STEPS.find(s => s / (to - from) * width >= gap) || Math.ceil((to - from) / width * gap / month) * month, out = [];
  const roomy = step < DAY || step / (to - from) * width >= 1.3 * gap;
  for (let local = Math.ceil((from + offset(from)) / step) * step; ; local += step) {
    const t = fromLocal(local);
    if (t > to) return out;
    const a = austin(t), day = a.hour === 0 && a.minute === 0;
    if (t >= from) out.push({ t, day, text: day ? `${roomy ? `${weekday(t)}, ` : ''}${MONTHS[a.month]} ${a.day}` : shortClock(t) });
  }
}

/* ---- load ---- */

export const OWNERS = ['system', 'filed', 'ci', 'unfiled']; // from the bottom of the chart
/** The load of each owner, null where it is unknown. Without any of them, no data came. */
export const owners = valueOf => OWNERS.every(o => valueOf(o) == null) ? null : Object.fromEntries(OWNERS.map(o => [o, valueOf(o) == null ? null : Math.max(0, valueOf(o))]));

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

/* ---- bars ---- */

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

/** An owner of load, in the words of a machine. At a computer that people sit at, other programs are their own work. */
export const ownerAt = (owner, yields) => yields && owner === 'unfiled' ? 'people' : owner;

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
  const mine = active(job) ? [`lhre wait ${job.id}`, `lhre log ${job.id} -f`, `lhre stop ${job.id} --why "REASON"`] : [`lhre log ${job.id}`];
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

/** The place of a job between others: what runs, then what waits, then what ended. */
export const placeInLine = job => ({ starting: 0, running: 0, paused: 0, queued: 1 })[job.state] ?? 2;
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
  return jobs.toSorted((a, b) => (key ? sign * compare(key(a, now), key(b, now)) : placeInLine(a) - placeInLine(b)) || newest(a, b));
}

/** The first page again, and the older jobs that were loaded before. */
export function mergeJobs(fresh, loaded) {
  const ids = new Set(fresh.map(j => j.id)), oldest = Math.min(...fresh.map(j => j.filed_at ?? Infinity));
  return [...fresh, ...loaded.filter(j => !ids.has(j.id) && (j.filed_at ?? 0) <= oldest)];
}
