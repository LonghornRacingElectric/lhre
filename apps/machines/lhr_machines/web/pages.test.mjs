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

const data = name => JSON.parse(readFileSync(new URL(`../../testdata/${name}.json`, import.meta.url)));
const all = (page, at = data('now').at) => {
  const ctx = { now: at, scale: 1, small: false, measure: t => t.length * 7, open: new Set(['values', 'runs', 'job:hil-430']), pointer: () => ({}), names: ['Ada Park'], claims: new Map(), change() {}, toggle() {}, go() {}, copy() {}, more() {} };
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
const drawNow = (a, search = '') => all(ctx => nowPage({ now: shape.now(a), search }, ctx));
const drawMachine = (a, load = data('load')) => { const m = shape.machine(a); return all(ctx => machinePage({ machine: m, load: shape.load(load), jobs: m.jobs, search: '' }, ctx)); };
const drawJob = a => all(ctx => jobPage({ job: shape.job(a), now: NOW }, ctx));
const now = (change = () => {}, search = '') => { const a = data('now'); change(a); return drawNow(a, search); };
const machine = (change = () => {}) => { const a = data('machine'); change(a); return drawMachine(a); };
const job = (name, change = () => {}) => { const a = { ...data(name), load: null }; change(a); return drawJob(a); };
const lane = (nodes, name) => inside(nodes.find(n => n.attrs?.['aria-label'] === name));

test('the first page answers who uses each machine, and until when', () => {
  // A reserved machine that nobody sits at.
  const page = now(a => { a.machines.find(m => m.name === 'beam-machine').yields = false; }), words = text(page);
  for (const fact of ['Failed: step scoring exited 125', 'Disk /home/electric/svn is 96% full', '426 Port lock', 'Crash and pause cases with the new repair, #793', 'after hil-430', 'filed 12:23 PM']) assert.ok(words.includes(fact), fact);
  assert.match(lane(page, 'hil'), /Open Full Free 12:59 to 1:18 PM, then hil-431 CPU 40 of 48 Memory 34 of 60 GB/);
  assert.match(lane(page, 'beam-machine'), /Reserved Dee Ito, end unknown Busy/);
  assert.match(lane(page, 'red-mesa'), /Exclusive Game server, personal Cam Reyes, since Dec 25, 12:00 PM, no end given/);
  assert.match(lane(page, 'Offline machines'), /3 machines bevo-orion, bevo-old, locuslock-base/);
});

test('an exclusive machine carries a solid tag and a strip over its time', () => {
  const page = now(a => { a.machines = a.machines.slice(0, 1); a.machines[0].mark = { machine: 'hil', state: 'exclusive', person: 'Ben Ortiz', reason: 'detector timing', from_at: a.at - 7200, until_at: a.at + 3600, until_kind: 'declared', job: 'hil-430' }; });
  assert.match(lane(page, 'hil'), /Exclusive Ben Ortiz, until 1:44 PM/);
  assert.ok(page.some(n => n.attrs?.class === 'st mark exclusive'));
  assert.ok(page.some(n => n.attrs?.class === 'strip exclusive in'));
  assert.ok(text(page).includes('Exclusive: Ben Ortiz, detector timing'));
});

test('the words of a strip stay in the chart when the mark lasts longer', () => {
  for (const until_at of [null, data('now').at + 7 * 86400]) {
    const page = now(a => { a.machines = a.machines.slice(0, 1); a.machines[0].mark = { machine: 'hil', state: 'closed', person: 'Ben Ortiz', reason: 'drive day '.repeat(30), from_at: a.at - 7200, until_at, until_kind: 'declared', job: null }; });
    const words = page.find(n => n.attrs?.class === 'strip closed in').kids.find(n => n.tag === 'text');
    assert.ok(words.kids[0].endsWith('…'));
    assert.ok(words.attrs.x + words.kids[0].length * 7 <= 900);
  }
});

test('a silent collector is named, and its old numbers are dimmed', () => {
  const page = now(a => { Object.assign(a.machines[0], { collector: 'silent', measured: null }); a.machines[0].sample.at = a.at - 3600; });
  assert.match(lane(page, 'hil'), /No data since 11:44 AM/);
  assert.equal(find(page, 'dl', 'dim').length, 1);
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
  for (const fact of ['personal', 'past its end', 'stalled', '12:34 PM', '10 min ago, still running']) assert.ok(row.includes(fact), fact);
});

test('a bar never leaves its frame, also with counts that cannot be', () => {
  const page = now(a => { a.jobs[0].units = { total: 20, done: 1, failed: 5, parallel: 1, items: [] }; });
  const styles = find(page, 'i', 'bad').map(n => n.attrs.style);
  assert.ok(styles.length > 0);
  for (const s of styles) assert.ok(!`${s.left} ${s.width}`.includes('-5') && !/\(-/.test(s.left), JSON.stringify(s));
});

test('the machine page shows work, processes, disks and values', () => {
  const words = text(machine());
  for (const fact of ['gz sim -s lite ekf_kill', '~/agents/tire/again', 'login 12:16 PM', '511 GB of 1.8 TB', '1.3 TB free', '212 GB', 'Disk /data failed to mount', '31% of the time', 'Takes jobs without a limit.']) assert.ok(words.includes(fact), fact);
  assert.ok(text(machine(a => { a.sample.disks[0].used = 1.7e12; })).includes('94%'));
  assert.match(text(machine(a => { Object.assign(a, { takes_jobs: true, caps: { max_threads: 12, max_memory: 16e9, allow_exclusive: false, low_priority: true, ask: '--production' } }); })), /at most 12 threads, at most 16 GB, no exclusive jobs, low priority\.\s+Add\s+--production/);
});

test('the job page tells what failed', () => {
  const words = text(job('job_failed'));
  for (const fact of ['36 of 36', ', 23 failed', 'Step scoring exited 125', 'Ran 12:26 AM to 2:33 AM, 2 h 07 min.', 'exit 125', 'hil:~/lhr-jobs/423', '91 CPU hours']) assert.ok(words.includes(fact), fact);
  assert.ok(!words.includes('lhr stop'));
  assert.ok(text(job('job')).includes('lhr stop hil-430 --why "REASON"'));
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
const buttons = nodes => find(nodes, 'button', 'do').map(inside);

test('the card of a claimed computer names the person, and only that person can give it back', () => {
  const page = person => all(ctx => nowPage({ now: beam(), search: '' }, { ...ctx, names: [person] }));
  assert.match(lane(page('Ada Park'), 'beam-machine'), /Dee Ito has it since 11:40 AM, claimed in #beam-machine\. To use it, ask in #beam-machine\./);
  assert.deepEqual(buttons(page('Ada Park')), []);
  assert.deepEqual(buttons(page('Dee Ito')), ['I\u2019m done']);
});

test('everybody can claim a free computer, and reads before the click what happens', () => {
  const calls = [], page = all(ctx => nowPage({ now: beam({ state: 'open', person: null, via: 'timeout' }, { sample: null, spark: null, collector: 'none', online: null }), search: '' }, { ...ctx, names: [], change: (...a) => calls.push(a) }));
  assert.match(lane(page, 'beam-machine'), /timed out at 11:40 AM\. Claim it Team jobs on it stop within a minute, and #beam-machine shows your name\. Unknown if it is online/);
  find(page, 'button', 'take')[0].attrs.onclick();
  assert.deepEqual(calls, [['beam-machine', 'claim']]);
});

test('no other machine offers a claim', () => {
  assert.deepEqual(buttons(now(a => { a.machines.forEach(m => { m.yields = false; }); })), []);
  assert.deepEqual(buttons(machine()), []);
});

test('an answer that says no is shown with its reason', () => {
  const page = all(ctx => nowPage({ now: beam(), search: '' }, { ...ctx, claims: new Map([['beam-machine', { error: 'Not claimed. Ben Ortiz has it.' }]]) }));
  const alert = page.find(n => n.attrs?.role === 'alert');
  assert.equal(inside(alert).trim(), 'Not claimed. Ben Ortiz has it.');
});

test('programs of people on their own computer are not unfiled work', () => {
  const a = beam(), m = a.machines.find(x => x.yields), work = { at: a.at, groups: [{ key: 'p', owner: 'unfiled', job: null, title: 'AnsysFWW', cpu: 40, memory: 9e10, cpu_seconds: 9000, started_at: a.at - 9000, nice: 0, folder: null, login: null, container: null, processes: [] }] };
  const marks = [m.mark, { ...m.mark, state: 'open', person: null, from_at: a.at - 9000, via: 'timeout' }, { ...m.mark, person: 'Ben Ortiz', from_at: a.at - 90000, via: 'site' }];
  const page = all(ctx => machinePage({ machine: { ...m, work, events: [], marks, folders: [], jobs: [] }, load: null, jobs: [], search: '' }, ctx)), said = text(page);
  assert.match(inside(page.find(n => n.tag === 'tr' && n.attrs.key === 'p')), /AnsysFWW People 40\.0/);
  assert.ok(!/unfiled/i.test(said));
  assert.ok(said.includes('People\u2019s own programs'));
  assert.match(said, /Ben Ortiz\s+claimed on this site\s+until 10:14 AM, timed out without an answer/);
  assert.equal(find(all(ctx => nowPage({ now: a, search: '' }, ctx)), 'i', 'people').length, 40);
});

test('the page for everybody works without an answer of the server, and speaks plainly', () => {
  const bare = text(all(ctx => howPage({ now: null }, ctx)));
  for (const fact of ['Move the mouse', 'Pick your name', 'asks this after 30 minutes', 'counts down 5 minutes', 'go on after 5 minutes', 'off', '#beam-machine', '#jobs-log', 'It is never disturbed', 'not touched']) assert.ok(bare.includes(fact), fact);
  assert.ok(!/agentd|slice|queue|cgroup|WSL|daemon/i.test(bare));
  assert.deepEqual(buttons(all(ctx => howPage({ now: beam({ state: 'open', person: null }) }, ctx))), ['Claim it']);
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
  assert.equal(calls.length, 7);
  for (const call of calls) assert.match(call, /['`], shape\.(now|me|jobs|job|machine|load)\)/);
  assert.match(code, /return shape\.mark\(body\)/);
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
