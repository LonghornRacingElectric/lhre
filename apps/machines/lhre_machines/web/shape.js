// The door for the answers of the server. Much of a record comes from a job or a machine, so a value
// can be wrong: an object in place of a text, a missing list, a date in the year 9999, a list without end.
// Here a wrong value becomes null, and the rest of its record stays. The pages show null as "unknown".
// So each page can trust the shape of its data, and one bad job costs only its bad values.

export const isRecord = v => v !== null && typeof v === 'object' && !Array.isArray(v);

/* ---- one value ---- */

const text = (letters = 400) => v => typeof v === 'string' ? v.slice(0, letters) : Number.isFinite(v) ? String(v) : null;
/** An entry of a list of words. */
const word = letters => v => text(letters)(v) || null;
/** A text that each record has. A page always shows it. */
const name = (letters = 400) => v => text(letters)(v) || 'unknown';
const id = v => typeof v === 'string' && /^[\w.-]{1,100}$/.test(v) ? v : null;
const number = (low = 0, high = 1e18) => v => typeof v === 'number' && v >= low && v <= high ? v : null;
/** From the year 2000 to the year 2100. */
const time = number(946684800, 4102444800);
const yes = v => v === true;
const oneOf = (words, other = null) => v => words.includes(v) ? v : other;

/* ---- many values ---- */

/** The good entries of a list, and at most `most` of them. A list that is missing is empty. */
const list = (shape, most) => v => Array.isArray(v) ? v.slice(0, most).map(shape).filter(x => x !== null) : [];
/** The values of a chart. A wrong one stays as a gap, because each one belongs to a time. */
const series = shape => v => Array.isArray(v) ? v.slice(0, 2000).map(shape) : [];
const map = (shape, most) => v => isRecord(v) ? Object.fromEntries(Object.entries(v).slice(0, most).map(([k, x]) => [k.slice(0, 100), shape(x)])) : {};
/** These fields and no others. Something that is not a record gives a record without values. */
const record = fields => v => Object.fromEntries(Object.entries(fields).map(([k, shape]) => [k, shape(isRecord(v) && Object.hasOwn(v, k) ? v[k] : undefined)]));
/** A record that can be missing, or that says nothing without the fields in `needs`. */
const maybe = (fields, ...needs) => v => {
  const found = isRecord(v) ? record(fields)(v) : null;
  return found && needs.every(k => found[k] !== null) ? found : null;
};

/* ---- the records of CONTRACT.md, with the fields that a page uses ---- */

const OWNERS = ['filed', 'ci', 'unfiled', 'system'];
const owners = shape => record(Object.fromEntries(OWNERS.map(o => [o, shape])));
const amount = number(), threads = number(1, 4096);
const login = maybe({ at: time, from: text(), person: text(), key: text() });
const part = { name: name(), started_at: time, ended_at: time, exit_code: number(-1e9, 1e9) };

export const mark = record({
  state: oneOf(['open', 'reserved', 'exclusive', 'paused', 'closed'], 'unknown'), person: text(), reason: text(2000), from_at: time, until_at: time,
  ended_at: time, until_kind: oneOf(['declared', 'approximate', 'indefinite', 'estimate', 'unknown']), job: id, via: oneOf(['lhre', 'slack', 'site', 'computer', 'timeout']),
});

/** How much a machine was used, each from 0 to 1. A mean of many samples can be a little over 1. */
const share = v => { const n = number(0, 1.01)(v); return n === null ? null : Math.min(1, n); };
const shares = { online: share, in_use: share, load: share, by_owner: owners(share) }, part_of_time = maybe({ at: time, ...shares }, 'at');
const used = { ...shares, days: list(part_of_time, 400), hours: v => Array.isArray(v) ? list(part_of_time, 200)(v) : null, up_since: time, tracked_since: time };
export const use = maybe({ from: time, to: time, team: record(used), machines: list(record({ name: name(100), ...used }), 200) }, 'from', 'to');

export const load = maybe({
  from: time, to: time, step: number(1, 1e8), t: series(time), busy: series(amount), busy_max: series(amount), by_owner: owners(series(number(-1, 1e6))),
  by_job: map(series(amount), 50), memory: series(amount), gpu: series(amount), temp: series(number(-100, 1000)),
}, 'from', 'to', 'step');

// A job without a number has no page and no place in a list.
const numbered = fields => v => { const found = record(fields)(v); return found.id === null ? null : found; };
export const job = numbered({
  id, machine: name(100), title: name(2000), person: name(), agent: text(), tool: text(), refs: list(word(100), 20), personal: yes, login,
  command: text(20000), folder: text(2000), commit: text(), image: text(),
  needs: record({ threads: amount, memory: amount, gpu: yes, exclusive: yes, spare: yes }), after: list(id, 50),
  state: oneOf(['queued', 'starting', 'running', 'paused', 'finished', 'failed', 'stopped', 'lost'], 'unknown'), reason: text(2000), notes: list(word(40), 20),
  filed_at: time, started_at: time, ended_at: time, exit_code: part.exit_code,
  actions: list(record({ at: time, what: name(40), person: name(), reason: name(2000) }), 200), steps: list(record(part), 200),
  units: maybe({ total: amount, done: amount, failed: amount, parallel: amount, items: list(record(part), 1000) }),
  end: record({ kind: oneOf(['declared', 'approximate', 'indefinite', 'estimate', 'unknown'], 'unknown'), low: time, high: time, basis: text() }),
  used: record({ cpu_seconds: amount, memory_peak: amount, disk_written: amount }), other_load: maybe({ mean: amount, max: amount, jobs: list(id, 50) }),
  result: text(2000), out: text(2000), log_tail: v => typeof v === 'string' ? v.slice(-200000) : null, load,
});
const jobsOf = list(job, 2000);

const sample = maybe({
  at: time, cpu: record({ busy: amount, by_owner: owners(amount), pressure: amount, load1: amount }), memory: record({ used: amount, total: amount }),
  gpu: list(record({ name: text(), util: amount, mem_used: amount, mem_total: amount, temp: number(-100, 1000) }), 16),
  disks: list(record({ mount: name(), total: number(1), used: amount }), 64), temps: map(number(-100, 1000), 32), missing: map(text(200), 32),
  power: maybe({ watts: amount, mode: text(), clocks: text() }),
});

const aMachine = {
  name: name(100), role: text(), os: text(), cpu: text(), threads, memory: amount, gpu: text(), version: text(), online: oneOf([true, false]), last_seen_at: time,
  collector: oneOf(['ok', 'silent', 'none']), takes_jobs: yes, yields: yes, only_by_name: yes, more: amount, mark, measured: oneOf(['idle', 'busy', 'full']), sample,
  free: record({ low: time, high: time, text: text() }), week: maybe({ online: share, in_use: share, load: share, tracked_since: time }),
  spark: maybe({ from_at: time, step: number(1, 1e6), points: series(maybe(Object.fromEntries(OWNERS.map(o => [o, amount])))) }, 'from_at', 'step'),
  caps: record({ max_threads: amount, max_memory: amount, allow_exclusive: v => v !== false, low_priority: yes, ask: text(100) }),
};

const group = record({
  key: name(), owner: oneOf(OWNERS), job: id, title: name(), cpu: amount, memory: amount, cpu_seconds: amount, started_at: time, nice: number(-20, 19),
  folder: text(2000), login, container: maybe({ name: text(), image: text() }),
  processes: list(record({ pid: amount, command: name(2000), cpu: amount, memory: amount, started_at: time, user: name(100) }), 50),
});
export const machine = record({
  ...aMachine, work: maybe({ at: time, groups: list(group, 300) }), events: list(record({ at: time, kind: text(40), text: name(2000) }), 300),
  marks: list(mark, 300), folders: list(record({ path: name(2000), used: amount, person: text() }), 300), jobs: jobsOf,
});

const run = record({ title: name(), ref: text(), actor: text(), started_at: time, url: text(2000) });
export const now = record({
  at: time, machines: list(record(aMachine), 200), jobs: jobsOf,
  attention: list(record({ level: oneOf(['bad', 'look'], 'look'), machine: text(100), job: id, text: name(2000), detail: text(2000), at: time }), 500),
  ci: maybe({ running: list(run, 50), waiting: amount, last: maybe({ conclusion: name(40), at: time }) }),
});

export const timeline = maybe({
  from: time, to: time, step: number(1, 1e8), t: series(time), jobs: jobsOf, more: amount,
  machines: list(record({ name: name(100), by_owner: owners(series(number(-1, 1e6))), marks: list(mark, 300) }), 200),
}, 'from', 'to', 'step');
export const jobs = record({ jobs: jobsOf, before: text() });
export const me = record({ email: text(), person: text(), names: list(word(400), 20) });
