// The pages from the example answers, as a person reads them. No browser: a page is a tree of plain objects.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';
import * as shape from './shape.js';
import { h, safeHref } from './dom.js';
import { howPage } from './how.js';
import { jobPage } from './job.js';
import { jobsPage } from './jobs.js';
import { machinePage } from './machine.js';
import { nowPage } from './now.js';
import { iconOf, jobBar } from './bars.js';
import { axisLabels, seriesOf } from './chart.js';
import { jobTable, shape as iconShape } from './parts.js';
import { toField } from './logic.js';
import { pieceOfAll, pieceOfOne, readView, windowOf } from './view.js';

const data = name => JSON.parse(readFileSync(new URL(`../../testdata/${name}.json`, import.meta.url)));
const all = (page, at = data('now').at, more = {}) => {
  const ctx = { now: at, scale: 1, small: false, measure: t => t.length * 7, open: new Set(['values', 'runs', 'job:hil-430']), pointer: () => ({}), names: ['Ada Park'], claims: new Map(), memory: () => ({}), change() {}, toggle() {}, go() {}, copy() {}, more() {}, ...more };
  const nodes = [], visit = n => {
    nodes.push(n);
    for (const k of [n.attrs?.draw ? n.attrs.draw(900) : n.kids || []].flat(Infinity)) if (k != null && k !== false) visit(k);
  };
  [page(ctx)].flat(Infinity).filter(Boolean).forEach(visit);
  return nodes;
};
const text = nodes => nodes.filter(n => typeof n !== 'object').join(' ').replaceAll('\u00a0', ' ');
const find = (nodes, tag, name = '') => nodes.filter(n => n.tag === tag && (n.attrs.class || '').split(' ').includes(name || n.attrs.class));
const inside = node => { const out = [], visit = n => typeof n === 'object' ? n.kids.forEach(visit) : out.push(n); visit(node); return out.join(' ').replaceAll('\u00a0', ' ').replace(/ +/g, ' '); };

// Each answer goes through the door, as in the browser.
const NOW = shape.now(data('now'));
/** What the address asks the axis for, and a loaded piece that has all of the time. */
const VIEW = (search = '', usual = '6h') => readView(search, NOW.at, usual), always = piece => ({ get: () => piece }), NOTHING = new Map();
const drawNow = (a, search = '', tiles = NOTHING) => all(ctx => nowPage({ now: shape.now(a), view: VIEW(search), tiles }, ctx));
const drawMachine = (a, load = data('load'), search = '') => { const m = shape.machine(a); return all(ctx => machinePage({ machine: m, view: VIEW(search, '24h'), tiles: always(pieceOfOne(shape.load(load), m.jobs, NOW.at)) }, ctx)); };
const drawJob = a => all(ctx => jobPage({ job: shape.job(a), now: NOW }, ctx));
const now = (change = () => {}, search = '', tiles = NOTHING) => { const a = data('now'); change(a); return drawNow(a, search, tiles); };
const machine = (change = () => {}) => { const a = data('machine'); change(a); return drawMachine(a); };
const job = (name, change = () => {}) => { const a = { ...data(name), load: null }; change(a); return drawJob(a); };
const lane = (nodes, name) => inside(nodes.find(n => n.attrs?.['aria-label'] === name));

test('the first page answers if one may use each machine, and until when', () => {
  // A reserved machine that nobody sits at.
  const page = now(a => { a.machines.find(m => m.name === 'beam-machine').yields = false; }), words = text(page);
  for (const fact of ['Failed: step scoring exited 125', 'Disk /home/electric/svn is 96% full', 'Crash and pause cases with the new repair, #793', 'after hil-430', 'filed 12:23 PM']) assert.ok(words.includes(fact), fact);
  assert.match(lane(page, 'hil'), /^hil Simulation and CI Free about 2 PM CPU 40 of 48 Memory 32 of 56 GB/);
  assert.match(lane(page, 'beam-machine'), /^beam-machine FEA and CFD Reserved, end unknown CPU/);
  assert.match(lane(page, 'red-mesa'), /^red-mesa Simulation Exclusive, no end Not measured$/);
  assert.match(lane(page, 'GitHub CI'), /^GitHub CI Hosted runners 1 running, 0 waiting Last run passed, 12:20 PM$/);
  assert.match(lane(page, 'Offline machines'), /3 machines bevo-orion, bevo-old, locuslock-base/);
});

test('no fact stands two times in the row of a machine', () => {
  const page = now();
  for (const name of ['hil', 'beam-machine', 'red-mesa']) assert.doesNotMatch(lane(page, name), /Busy|Idle|Full|Free.*Free|since|Game server|claimed/);
  // The reason of a claim is the title of its bar.
  assert.ok(text(page).includes('Game server, personal') && text(page).includes('Claimed in #beam-machine'));
});

test('the words beside a bar stand on the page, and words in a bar stand on the bar', () => {
  const page = now(), bars = barNodes(page).length, papers = find(page, 'rect', 'paper').length;
  assert.ok(papers > 0 && papers < bars, `${papers} of ${bars}`);
});

/** The parts of each bar, in the order in which one reads them. */
const barNodes = page => page.filter(n => n.attrs?.class?.startsWith?.('job '));
const barsOf = page => barNodes(page).map(n => { const seen = [], visit = k => { if (typeof k === 'string') seen.push(k.replaceAll('\u00a0', ' ')); else { if (k.attrs.class?.startsWith('shape')) seen.push('icon'); k.kids.forEach(visit); } }; n.kids.forEach(visit); return [n.attrs['aria-label'], seen]; });

test('each bar has an icon, a person, a title and a time, and the number of the job stands in the tooltip', () => {
  const bars = new Map(barsOf(now()).map(([tip, seen]) => [tip.split(',')[0], [tip, seen]]));
  assert.deepEqual(new Set(bars.get('Exclusive')[1]), new Set(['icon', 'Cam Reyes', 'Game server, personal', 'no end']));
  assert.deepEqual(new Set(bars.get('CI')[1]), new Set(['icon', 'CI', 'Repair the locks inside a Fast DDS port'.slice(0, bars.get('CI')[1].find(s => s.startsWith('Repair')).length - 1) + '\u2026']));
  assert.deepEqual(now().filter(n => n.tag === 'a' && n.attrs.class?.startsWith?.('job ')).map(n => n.attrs.href).filter(href => href.includes('430')), ['/j/hil-430']);
  assert.match(bars.get('hil-430')[0], /^hil-430, Crash and pause cases with the new repair, #793, Running, Ada Park, ends 12:59/);
  for (const [tip, seen] of bars.values()) assert.ok(!seen.some(s => /^\d+ |hil-\d/.test(s) && !/left|so far|over/.test(s)), `${tip}: ${seen}`);
});

test('what needs a look names the job as its bar does', () => {
  const rows = find(now(), 'section', 'attention')[0].kids[0].kids;
  assert.match(inside(rows[0]), /^Ada Park Synthetic tire on our car: gate and faults Failed: step scoring exited 125/);
  // An older job is not in the answer, so its number is the way to it.
  assert.match(inside(find(now(a => { a.jobs = []; }), 'section', 'attention')[0].kids[0].kids[0]), /^hil-423 Failed/);
});

test('an exclusive job that holds its machine is one bar with a frame, and the status says until when', () => {
  const page = now(a => { a.machines = a.machines.slice(0, 1); a.jobs[0].needs.exclusive = true; a.machines[0].mark = { machine: 'hil', state: 'exclusive', person: 'Ben Ortiz', reason: 'detector timing', from_at: a.at - 7200, until_at: a.at + 3600, until_kind: 'declared', job: 'hil-430' }; });
  assert.match(lane(page, 'hil'), /Exclusive until 1:44 PM CPU/);
  assert.equal(find(page, 'rect', 'b-alone').length, 0);
  assert.equal(find(page, 'rect', 'frame').length, 1);
  assert.equal(barsOf(page).filter(([tip]) => tip.startsWith('hil-430')).length, 1);
});

test('the words of a mark stay in the chart when it lasts longer', () => {
  for (const until_at of [null, data('now').at + 7 * 86400]) {
    const page = now(a => { a.machines = a.machines.slice(0, 1); a.jobs = []; a.machines[0].mark = { machine: 'hil', state: 'closed', person: 'Ben Ortiz', reason: 'drive day '.repeat(30), from_at: a.at - 7200, until_at, until_kind: 'declared', job: null }; });
    const title = find(page, 'text', 't').find(n => n.kids[0].startsWith('Drive day'));
    assert.ok(title.kids[0].endsWith('\u2026'));
    assert.ok(title.attrs.x + title.kids[0].length * 7 <= 900);
  }
});

test('a silent collector is named, and its old numbers are dimmed', () => {
  const page = now(a => { Object.assign(a.machines[0], { collector: 'silent', measured: null }); a.machines[0].sample.at = a.at - 3600; });
  assert.match(lane(page, 'hil'), /^hil Simulation and CI No data since 11:44 AM CPU/);
  assert.equal(find(page, 'div', 'dim').length, 1);
});

test('the jobs that the answer leaves out are counted, with a way to them', () => {
  const links = page => page.filter(n => n.tag === 'a' && / more jobs? on /.test(inside(n))).map(n => [inside(n), n.attrs.href]);
  const some = a => { a.machines.find(m => m.name === 'hil').more = 340; a.machines.find(m => m.name === 'jet-sone').more = 1; a.machines.find(m => m.name === 'beam-machine').more = 0; };
  assert.deepEqual(links(now(some)), [['340 more jobs on hil', '/jobs?machine=hil'], ['1 more job on jet-sone', '/jobs?machine=jet-sone']]);
  assert.match(text(now(some)), /and +340 more jobs on hil/);
  assert.match(text(machine(m => { m.more = 340; })), /and +340 more jobs on hil/);
  assert.deepEqual(links(machine(m => { m.more = 340; })), [['340 more jobs on hil', '/jobs?machine=hil']]);
  // None, a server that does not send the number yet, and a wrong number.
  for (const more of [0, undefined, null, -3, '340', 1e300, { tag: 'meta' }]) {
    assert.deepEqual(links(now(a => { for (const m of a.machines) m.more = more; })), []);
    assert.deepEqual(links(machine(m => { m.more = more; })), []);
  }
  // Nobody may read "No job runs" while the answer leaves jobs out.
  const noJobs = more => text(now(a => { a.jobs = []; a.machines[0].more = more; })).includes('No job runs or waits.');
  assert.deepEqual([noJobs(0), noJobs(5)], [true, false]);
});

test('a page without machines, jobs or an answer from GitHub', () => {
  const words = text(now(a => Object.assign(a, { machines: [], jobs: [], attention: [], ci: null })));
  for (const fact of ['Nothing needs a look.', 'No machine has sent data yet.', 'No job runs or waits.', 'unknown']) assert.ok(words.includes(fact), fact);
});

test('a job past its end, a stalled job and a personal job say so in the table', () => {
  const page = now(a => { Object.assign(a.jobs[0], { personal: true, notes: ['past_end', 'stalled'], end: { kind: 'declared', low: a.at - 600, high: a.at - 600, basis: null } }); });
  const row = inside(page.find(n => n.tag === 'tr' && n.attrs.key === 'hil-430'));
  assert.ok(!row.includes('past its end'));
  for (const fact of ['personal', 'stalled', '12:34 PM', '10 min ago, still running']) assert.ok(row.includes(fact), fact);
});

test('a bar never leaves its frame, also with counts that cannot be', () => {
  const page = now(a => { a.jobs[0].units = { total: 20, done: 1, failed: 5, parallel: 1, items: [] }; });
  const styles = find(page, 'i', 'bad').map(n => n.attrs.style);
  assert.ok(styles.length > 0);
  for (const s of styles) assert.ok(!`${s.left} ${s.width}`.includes('-5') && !/\(-/.test(s.left), JSON.stringify(s));
});

test('the machine page shows work, processes, disks and values', () => {
  const words = text(machine());
  for (const fact of ['gz sim -s lite ekf_kill', '~/agents/tire/again', 'login 12:16 PM', '476 GB of 1.6 TB', '1.2 TB free', '197 GB', 'Disk /data failed to mount', '31% of the time', 'Takes jobs without a limit.']) assert.ok(words.includes(fact), fact);
  assert.ok(text(machine(a => { a.sample.disks[0].used = 1.7e12; })).includes('94%'));
  assert.match(text(machine(a => { Object.assign(a, { takes_jobs: true, caps: { max_threads: 12, max_memory: 16e9, allow_exclusive: false, low_priority: true, ask: '--production' } }); })), /at most 12 threads, at most 15 GB, no exclusive jobs, low priority\.\s+Add\s+--production/);
});

test('the job page tells what failed', () => {
  const words = text(job('job_failed'));
  for (const fact of ['36 of 36', ', 23 failed', 'Step scoring exited 125', 'Ran 12:26 AM to 2:33 AM, 2 h 07 min.', 'exit 125', 'hil:~/lhre-jobs/423', '91 CPU hours']) assert.ok(words.includes(fact), fact);
  assert.ok(!words.includes('lhre stop'));
  assert.ok(text(job('job')).includes('lhre stop hil-430 --why "REASON"'));
});

test('the job page tells who stopped or paused it, and why', () => {
  const actions = [{ at: data('job').started_at + 60, what: 'pause', person: 'Ben Ortiz', reason: 'needs the GPU' }];
  assert.match(text(job('job', j => Object.assign(j, { state: 'paused', actions }))), /Paused by Ben Ortiz {1,2}at 12:18 PM: needs the GPU/);
  const late = text(job('job', j => { j.end = { kind: 'declared', low: data('now').at - 3600, high: data('now').at - 3600, basis: null }; }));
  assert.match(late, /Should have ended\s+11:44 AM , 1 h 00 min ago\./);
});

test('the heads of the job list sort, and the address keeps the filters', () => {
  const page = all(ctx => jobsPage({ list: { ...data('jobs'), before: '5~hil-1' }, now: data('now'), me: { person: 'Ada Park' }, search: '?machine=hil&sort=-time' }, ctx));
  const head = page.find(n => n.attrs?.class === 'c-time' && n.tag === 'th');
  assert.equal(head.attrs['aria-sort'], 'descending');
  assert.equal(head.kids[0].attrs.href, '/jobs?machine=hil&sort=time');
  assert.ok(text(page).includes('Load more'));
});

/** The example answers, with a Beam machine that gives way to people. */
const beam = (mark = {}, more = {}) => {
  const a = data('now'), m = a.machines.find(x => x.name === 'beam-machine');
  Object.assign(m, { yields: true, mark: { ...m.mark, via: 'slack', ...mark }, ...more });
  return a;
};
const buttons = nodes => nodes.filter(n => n.tag === 'button' && ['do', 'small-do'].includes(n.attrs.class?.split(' ')[0])).map(n => inside(n).trim());

test('the person of a claim stands on its bar, and only that person can give the computer back', () => {
  const page = person => all(ctx => nowPage({ now: beam(), view: VIEW(), tiles: NOTHING }, { ...ctx, names: [person] }));
  assert.match(lane(page('Ada Park'), 'beam-machine'), /^beam-machine FEA and CFD Claimed, no end CPU/);
  assert.deepEqual(buttons(page('Ada Park')), []);
  assert.deepEqual(buttons(page('Dee Ito')), ['I\u2019m done']);
  // The page of the machine has all of it.
  const own = all(ctx => machinePage({ machine: shape.machine(beam().machines.find(m => m.yields)), view: VIEW('', '24h'), tiles: NOTHING }, ctx));
  assert.match(text(own), /Dee Ito\s+has it since 11:40 AM, claimed in #beam-machine\.\s+To use it, ask in #beam-machine\./);
});

test('everybody can claim a free computer, and reads before the click what happens', () => {
  const calls = [], draw = told => all(ctx => nowPage({ now: beam({ state: 'open', person: null, via: 'timeout' }, { sample: null, spark: null, collector: 'none', online: null }), view: VIEW(), tiles: NOTHING }, { ...ctx, names: [], told, tell: (...a) => calls.push(['tell', ...a]), change: (...a) => calls.push(a) }));
  const press = (page, pointerType) => { const { onpointerdown, onclick } = find(page, 'button', 'small-do')[0].attrs; onpointerdown({ pointerType }); onclick(); };
  assert.match(lane(draw(), 'beam-machine'), /^beam-machine FEA and CFD Free now Claim Team jobs on it stop within a minute, and #beam-machine shows your name\. Not measured/);
  press(draw(), 'mouse');
  // A finger cannot hover. Its first tap opens the note, and the second one claims.
  press(draw(), 'touch');
  press(draw('beam-machine'), 'touch');
  assert.deepEqual(calls, [['beam-machine', 'claim'], ['tell', 'beam-machine'], ['beam-machine', 'claim']]);
});

test('no other machine offers a claim', () => {
  assert.deepEqual(buttons(now(a => { a.machines.forEach(m => { m.yields = false; }); })), []);
  assert.deepEqual(buttons(machine()), []);
});

test('an answer that says no is shown with its reason', () => {
  const page = all(ctx => nowPage({ now: beam(), view: VIEW(), tiles: NOTHING }, { ...ctx, claims: new Map([['beam-machine', { error: 'Not claimed. Ben Ortiz has it.' }]]) }));
  const alert = page.find(n => n.attrs?.role === 'alert');
  assert.equal(inside(alert).trim(), 'Not claimed. Ben Ortiz has it.');
  assert.ok(page.some(n => n.attrs?.class === 'ask told'));
});

test('programs of people on their own computer are not unfiled work', () => {
  const a = beam(), m = a.machines.find(x => x.yields), work = { at: a.at, groups: [{ key: 'p', owner: 'unfiled', job: null, title: 'AnsysFWW', cpu: 40, memory: 9e10, cpu_seconds: 9000, started_at: a.at - 9000, nice: 0, folder: null, login: null, container: null, processes: [] }] };
  const marks = [m.mark, { ...m.mark, state: 'open', person: null, from_at: a.at - 9000, via: 'timeout' }, { ...m.mark, person: 'Ben Ortiz', from_at: a.at - 90000, via: 'site' }];
  const page = all(ctx => machinePage({ machine: { ...m, work, events: [], marks, folders: [], jobs: [] }, view: VIEW('', '24h'), tiles: NOTHING }, ctx)), said = text(page);
  assert.match(inside(page.find(n => n.tag === 'tr' && n.attrs.key === 'p')), /AnsysFWW People 40\.0/);
  assert.ok(!/unfiled/i.test(said));
  assert.ok(said.includes('People\u2019s own programs'));
  assert.match(said, /Ben Ortiz\s+Claimed on this site\s+until 10:14 AM, timed out without an answer/);
  assert.equal(find(all(ctx => nowPage({ now: a, view: VIEW(), tiles: NOTHING }, ctx)), 'i', 'people').length, 40);
});

test('the page for everybody works without an answer of the server, and speaks plainly', () => {
  const bare = text(all(ctx => howPage({ now: null }, ctx)));
  for (const fact of ['Move the mouse', 'Pick your name', 'asks this after 30 minutes', 'counts down 5 minutes', 'go on after 5 minutes', 'off', '#beam-machine', '#jobs-log', 'It is never disturbed', 'not touched']) assert.ok(bare.includes(fact), fact);
  assert.ok(!/agentd|slice|queue|cgroup|WSL|daemon/i.test(bare));
  assert.deepEqual(buttons(all(ctx => howPage({ now: beam({ state: 'open', person: null }) }, ctx))), ['Claim it']);
});

test('each missing number has its reason, short on the first page and in full on the page of the machine', () => {
  const gpu = [{ name: 'Radeon 780M', util: null, mem_used: null, mem_total: null, temp: null }, { name: 'RTX 3060', util: 12, mem_used: 2 ** 30, mem_total: 12 * 2 ** 30, temp: 44 }];
  const change = s => Object.assign(s, { gpu, temps: { cpu: null, gpu: 44 }, missing: { 'gpu.util': 'no driver', 'gpu.mem_used': 'no driver', 'gpu.temp': 'no driver', 'temps.cpu': 'Windows does not give it', 'cpu.pressure': 'this kernel does not count it' } });
  const first = now(a => change(a.machines[0].sample)), value = name => first.find(n => n.tag === 'dd' && n.attrs.title?.includes(name));
  assert.match(lane(first, 'hil'), /GPU 12% .*Hottest 44 °C GPU$/);
  assert.equal(value('Radeon').attrs.title, 'RTX 3060: 12%, Radeon 780M: no driver');
  assert.equal(value('Windows').attrs.title, 'GPU 44 °C, CPU: Windows does not give it');
  const words = text(machine(a => { change(a.sample); a.sample.cpu.pressure = null; })).replace(/ +/g, ' ');
  assert.match(words, /CPU temperature Windows does not give it Waiting for CPU this kernel does not count it/);
  assert.match(words, /Radeon 780M No driver RTX 3060 12%, 1 of 12 GB, 44 °C/);
  assert.doesNotMatch(words, /GPU temperature/);
});

/* ---- the movable axis ---- */

const H = 3600, piece = (over = {}) => {
  const from = NOW.at - 40 * H, t = Array.from({ length: 40 }, (_, i) => from + i * H), load = v => Object.fromEntries(['filed', 'ci', 'unfiled', 'system'].map(o => [o, t.map(v[o] || (() => 0))]));
  return pieceOfAll(shape.timeline({ from, to: NOW.at, step: H, t, more: 0, jobs: [], machines: [{ name: 'hil', by_owner: load({ filed: (_, i) => i < 10 ? null : 24, ci: (_, i) => i < 10 ? null : 6, unfiled: (_, i) => i < 10 ? null : 0, system: (_, i) => i < 10 ? null : 0 }), marks: [] }], ...over }), NOW.at);
};
const at = hours => toField(NOW.at + hours * H), past = (from, to) => `?from=${at(from)}&to=${at(to)}`;
const tool = (page, name) => page.find(n => n.attrs?.['aria-label'] === name).attrs;

test('the tools lead to an address, and "Now" is there only when one is away', () => {
  const live = now(), away = now(() => {}, past(-20, -12));
  assert.deepEqual(find(find(live, 'div', 'tools')[0].kids, 'nav', 'seg')[2].kids.map(a => [inside(a), a.attrs.href, a.attrs['aria-current'] ?? null]), [['3 h', '/?range=3h', null], ['6 h', '/', 'true'], ['12 h', '/?range=12h', null], ['1 day', '/?range=24h', null], ['1 week', '/?range=7d', null]]);
  assert.equal(tool(live, 'Later').href, undefined);
  assert.equal(tool(live, 'Later')['aria-disabled'], 'true');
  assert.equal(tool(away, 'Later').href, `/${past(-16, -8)}`);
  assert.equal(tool(away, 'Show a longer time').href, `/${past(-24, -8)}`);
  assert.deepEqual([live, away].map(page => find(page, 'a', 'to-now').map(a => a.attrs.href)), [[], ['/']]);
  const gone = [], jump = all(ctx => nowPage({ now: shape.now(data('now')), view: VIEW(past(-20, -12)), tiles: NOTHING }, { ...ctx, go: url => gone.push(url) })).find(n => n.tag === 'input' && n.attrs.type === 'datetime-local');
  assert.equal(jump.attrs.value, at(-20));
  jump.attrs.onchange({ target: { value: at(-30) } });
  jump.attrs.onchange({ target: { value: '' } });
  assert.deepEqual(gone, [`/${past(-30, -22)}`]);
  assert.equal(tool(drawMachine(data('machine')), 'Earlier').href.split('?')[0], '/m/hil');
});

test('in the past the chart says so, and the two sides stay with the present', () => {
  const live = now(), away = now(() => {}, past(-20, -12)), around = now(() => {}, past(-7, 1));
  assert.match(text(away), /The chart shows the past: Dec 27, 4:44 PM to Dec 28, 12:44 AM\. +All else is from now\./);
  assert.deepEqual([live, around, away].map(page => find(page, 'span', 'now-head').length), [0, 0, 2]);
  assert.doesNotMatch(text(around) + text(live), /The chart shows the past/);
  assert.equal(lane(away, 'hil'), lane(live, 'hil'));
  // An old piece can still say that a job runs. The status does not believe it.
  const old = { ...data('now').jobs[0], id: 'hil-3', needs: { threads: 48 }, end: { kind: 'unknown', low: null, high: null, basis: null } };
  assert.equal(lane(now(() => {}, past(-20, -12), always(piece({ jobs: [old] }))), 'hil'), lane(live, 'hil'));
  assert.match(text(away), /GitHub has the runs from before/);
});

test('time without a measurement, time without data yet and time without load look different', () => {
  const shown = (search, tiles) => { const page = now(a => { a.machines = a.machines.slice(0, 1); a.jobs = []; }, search, tiles); return ['blank', 'u-none', 'a-filed', 'a-ci'].map(name => find(page, 'path', name).filter(n => n.attrs.d).length > 0); };
  assert.deepEqual(shown(past(-38, -32), always(piece())), [false, true, true, false]);
  assert.deepEqual(shown(past(-20, -14), always(piece())), [false, true, true, true].map((v, i) => i === 1 ? false : v));
  assert.deepEqual(shown(past(-38, -32), NOTHING)[0], true);
  // The load that comes with each update fills the last 12 hours until the pieces are there.
  assert.equal(shown('', NOTHING)[0], false);
});

test('the jobs of a loaded piece are bars too, and a newer record of a job wins', () => {
  const old = { ...data('now').jobs.find(j => j.id === 'hil-427'), id: 'hil-3', title: 'Old sweep', started_at: NOW.at - 19 * H, ended_at: NOW.at - 13 * H }, stale = { ...data('now').jobs[0], title: 'Stale' };
  const tiles = always(piece({ jobs: [old, stale], more: 7 }));
  const tips = search => barsOf(now(() => {}, search, tiles)).map(([tip]) => tip);
  assert.ok(tips(past(-20, -12)).some(tip => tip.startsWith('hil-3, Old sweep, Finished')));
  assert.ok(!tips('').some(tip => tip.includes('Stale')));
  // A mark from before has its end, and it took its time.
  const mark = { machine: 'hil', state: 'closed', person: 'Ben Ortiz', reason: 'new disk', from_at: NOW.at - 19 * H, until_at: null, until_kind: 'unknown', job: null, via: 'lhre', ended_at: NOW.at - 15 * H }, by_owner = { filed: [], ci: [], unfiled: [], system: [] };
  const [tip, seen] = barsOf(now(() => {}, past(-20, -12), always(piece({ machines: [{ name: 'hil', by_owner, marks: [mark] }] })))).find(([tip]) => tip.startsWith('Closed'));
  assert.equal(tip.replaceAll('\u00a0', ' '), 'Closed, Ben Ortiz, New disk, Dec 27, 5:44 to 9:44 PM');
  assert.ok(seen.includes('took 4 h'));
  // The server sends the 500 longest jobs of a piece. The page says how many it leaves out.
  assert.match(text(now(() => {}, past(-20, -12), tiles)), /7 shorter jobs of this time/);
});

test('no time of the axis stands below the tag with the present time, also at the edges', () => {
  for (let moved = -2; moved <= 6; moved += 0.1) {
    const nodes = axisLabels({ from: NOW.at - (2 + moved) * H, to: NOW.at + (6 - moved) * H, now: NOW.at }, 800, { scale: 1 }).flat(9).filter(Boolean), tag = nodes.find(n => n.attrs.class === 'nowtag');
    if (!tag) continue;
    const [a, b] = [tag.kids[0].attrs.x, tag.kids[0].attrs.x + tag.kids[0].attrs.width];
    assert.ok(a >= 0 && b <= 800, `the tag at ${a}`);
    for (const t of nodes.filter(n => n.tag === 'text')) { const long = t.kids[0].length * 7.4, x = t.attrs.x - { start: 0, middle: long / 2, end: long }[t.attrs['text-anchor']]; assert.ok(x >= b || x + long <= a, `${t.kids[0]} at ${moved}`); }
  }
});

test('a line never leaves its chart, also with a value over the top', () => {
  const made = seriesOf([5, 300, null, 50].map((v, i) => ({ from: i * 10, to: i * 10 + 10, v })), p => p.v, 100);
  assert.equal(made.line, 'M5 0.05L15 1M35 0.5');
  assert.equal(made.under, 'M0 0V0.05H10V0ZM10 0V1H20V0ZM30 0V0.5H40V0Z');
});

test('a move draws the charts from the same view, without a new page', () => {
  const view = VIEW(past(-20, -12)), tree = [nowPage({ now: shape.now(data('now')), view, tiles: always(piece()) }, { now: NOW.at, scale: 1, small: false, measure: t => t.length * 7, open: new Set(), names: [], claims: new Map(), memory: () => ({}), pointer: () => ({}) })].flat(Infinity).filter(Boolean);
  const draws = [], visit = n => { if (n.attrs?.draw) draws.push(n.attrs.draw); n.kids?.forEach(visit); };
  tree.forEach(visit);
  const labels = () => draws[0](900).kids.flatMap(k => k.kids).join(' ').replaceAll('\u00a0', ' ');
  const before = labels();
  Object.assign(view, { from: view.from - 2 * H, to: view.to - 2 * H });
  assert.notEqual(labels(), before);
  assert.match(labels(), /^3 PM/);
});

const BAD = '<img src=x onerror=alert(1)>';
test('text from a machine stays text, on each page', () => {
  const spoil = value => typeof value === 'string' ? BAD : Array.isArray(value) ? value.map(spoil) : value && typeof value === 'object' ? Object.fromEntries(Object.entries(value).map(([k, v]) => [k, ['state', 'kind', 'owner', 'collector', 'measured', 'until_kind', 'level', 'notes', 'what', 'machine', 'id', 'after'].includes(k) ? v : spoil(v)])) : value;
  const spoiled = beam(), m = spoiled.machines.find(x => x.yields);
  Object.assign(m.mark, { person: BAD, reason: BAD, via: BAD });
  const pages = [all(ctx => howPage({ now: spoiled }, ctx)), now(a => Object.assign(a, spoil(a))), machine(a => Object.assign(a, spoil(a))), job('job', a => Object.assign(a, spoil(a))), job('job_failed', a => Object.assign(a, spoil(a)))];
  for (const page of pages) {
    assert.ok(text(page).includes(BAD));
    assert.deepEqual(page.filter(n => ['img', 'script', 'iframe', 'object', 'style'].includes(n.tag)), []);
    for (const n of page) if (n.attrs?.href) assert.ok(!safeHref(n.attrs.href) || !n.attrs.href.includes('<'), n.attrs.href);
  }
});

test('a link goes to this site or to GitHub only', () => {
  for (const good of ['/j/hil-430', '/?past=3h', '?range=7d', '#work', 'https://github.com/LonghornRacingElectric/lhre/issues/793']) assert.equal(safeHref(good), good);
  for (const bad of ['javascript:alert(1)', ' javascript:alert(1)', '//evil.example', '/\\evil.example', 'https://evil.example', 'https://github.com.evil.example/', 'data:text/html,x', '/\t/evil.example', '/\n/evil.example', '/j/1\\x']) assert.equal(safeHref(bad), null);
});

test('each answer of the server goes through the door', () => {
  // The claim is the one call that is not here. Its answer goes through the door where it arrives.
  const code = readFileSync(new URL('./app.js', import.meta.url), 'utf8'), calls = code.match(/(?<!fetch\()['`]\/api\/v1\/[^'`]*['`].{0,20}/g);
  assert.equal(calls.length, 9);
  for (const call of calls) assert.match(call, /['`], shape\.(now|me|jobs|job|machine|load|use|timeline)\)/);
  assert.match(code, /return shape\.mark\(body\)/);
});

test('one job has one icon, on its bar and in the lists', () => {
  const draw = job => all(ctx => [jobTable([job], ctx, { label: 'x' })]).find(n => n.tag === 'path').attrs.d, base = NOW.jobs[0], some = { ...base.units, done: 20, failed: 1 };
  for (const [over, icon] of [[{ state: 'finished', units: some }, 'look'], [{ state: 'finished', units: null }, 'finished'], [{ state: 'paused', units: some }, 'look'], [{ state: 'failed', units: some }, 'failed'], [{ state: 'running', notes: ['past_end'] }, 'look']]) {
    const job = { ...base, ended_at: null, notes: [], ...over };
    assert.equal(iconOf(job), icon);
    assert.equal(jobBar(job, NOW.at).icon, icon);
    assert.equal(draw(job), iconShape(icon).attrs.d);
  }
});

test('on a phone the machines come before the list of what needs a look', () => {
  const order = small => { const page = all(ctx => nowPage({ now: NOW, view: VIEW(), tiles: NOTHING }, ctx), NOW.at, { small }); return page.findIndex(n => n.attrs?.class === 'attention') - page.findIndex(n => n.attrs?.class === 'board'); };
  assert.ok(order(false) < 0 && order(true) > 0);
});

test('a machine that is closed or taken does not say that it takes jobs', () => {
  const said = mark => text(machine(a => { Object.assign(a.mark, { person: 'Dee Ito', from_at: NOW.at - 60, until_at: null, until_kind: null, ...mark }); }));
  assert.match(said({ state: 'exclusive' }), /No other job starts while it is exclusive\./);
  assert.match(said({ state: 'reserved' }), /Only Dee Ito starts jobs now\./);
  assert.doesNotMatch(said({ state: 'closed' }), /Takes jobs/);
  assert.match(said({ state: 'open' }), /Takes jobs without a limit/);
  assert.match(text(machine(a => { a.only_by_name = true; })), /Takes jobs only if they name it\./);
});

test('each chart with values tells the pointer its time', () => {
  const seen = [], note = { pointer: opt => { seen.push(opt); return {}; } };
  all(ctx => jobPage({ job: shape.job({ ...data('job'), load: data('load') }), now: NOW }, ctx), NOW.at, note);
  all(ctx => nowPage({ now: NOW, view: VIEW(), tiles: NOTHING }, ctx), NOW.at, note);
  assert.ok(seen.some(opt => opt.points));
  for (const opt of seen.filter(o => o.points)) assert.ok(Number.isFinite(windowOf(opt).to - windowOf(opt).from));
});

test('the files allow a strict Content-Security-Policy', () => {
  const folder = new URL('./', import.meta.url), names = readdirSync(folder), read = n => readFileSync(new URL(n, folder), 'utf8');
  const html = read('index.html');
  assert.ok(!/<style|style=|\son\w+=|<script(?![^>]*src=)/.test(html));
  for (const name of names.filter(n => /\.(js|css|html)$/.test(n))) {
    const code = read(name);
    assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function/.test(code), name);
    const outside = [...code.matchAll(/https?:\/\/[\w.]+/g)].map(m => m[0]).filter(u => !['http://www.w3.org', 'https://github.com'].includes(u));
    assert.deepEqual(outside, [], name);
  }
});

test('a job of a machine that left still has its page', () => {
  const gone = job('job_failed', a => { a.id = 'blue-hill-7'; a.machine = 'blue-hill'; });
  assert.ok(!NOW.machines.some(m => m.name === 'blue-hill'));
  for (const fact of ['blue-hill-7', 'blue-hill', 'Exit code']) assert.ok(text(gone).includes(fact), fact);
  const page = now(a => { a.jobs.push({ ...data('job_failed'), id: 'blue-hill-7', machine: 'blue-hill', ended_at: a.at - 60 }); });
  assert.ok(lane(page, 'hil') && !page.some(n => n.attrs?.['aria-label'] === 'blue-hill'));
});
