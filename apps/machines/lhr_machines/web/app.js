// The address, the answers of the server, and the update each 10 seconds.

import { h, render } from './dom.js';
import { clock, duration, hasFailure, jobsQuery, mergeJobs, namesOf, newerMark, readFilters, readRange, sentence } from './logic.js';
import { patterns } from './parts.js';
import { hide, pointer } from './pointer.js';
import * as shape from './shape.js';
import { howPage } from './how.js';
import { jobPage } from './job.js';
import { jobsPage } from './jobs.js';
import { machinePage } from './machine.js';
import { nowPage } from './now.js';
import { readUse, useFrom, usePage } from './use.js';

const EVERY = 10000, TIMEOUT = 8000, PAGE = 50, PAGES = 8, USE_AGE = 300;
const root = document.getElementById('app'), answers = new Map(), scrolls = new Map(), open = new Set(), claims = new Map();
let server = null; // the time of the server at a moment of our own clock
let trouble = null, copied = null, told = null, timer = null, turn = 0, drawn = false;

const now = () => server ? server.at + (performance.now() - server.here) / 1000 : Date.now() / 1000;

/* ---- the server ---- */

class Trouble extends Error {}

/** An answer in the shape that the pages expect. */
async function get(path, shaped) {
  let answer;
  try {
    // Without a sign-in, Cloudflare sends us to its own site. Do not follow, so that we see it.
    answer = await fetch(path, { redirect: 'manual', signal: AbortSignal.timeout(TIMEOUT) });
    if (answer.ok) {
      const body = await answer.json();
      if (shape.isRecord(body)) return shaped(body);
    }
  } catch {
    throw new Trouble('silent');
  }
  if (answer.status === 404) return { missing: true };
  throw new Trouble(answer.type === 'opaqueredirect' || answer.status === 401 || answer.status === 403 ? 'signin' : 'silent');
}

/** Jobs from `before` on, until one page is full. The server does not know failed runs, so we pick those. */
async function jobsFrom(filters, before) {
  const jobs = [], failures = filters.state === 'failures';
  for (let i = 0; i < PAGES; i++) {
    const page = await get(`/api/v1/jobs?${jobsQuery(filters, now(), failures ? 4 * PAGE : PAGE, before)}`, shape.jobs);
    jobs.push(...(failures ? page.jobs.filter(hasFailure) : page.jobs));
    before = page.before;
    if (before == null || jobs.length >= PAGE) break;
  }
  return { jobs, before };
}

/** Claim a computer or give it back. An error has the words for the reader. */
async function change(name, action) {
  let answer, body = null;
  try {
    answer = await fetch(`/api/v1/machines/${encodeURIComponent(name)}/${action}`, {
      method: 'POST', redirect: 'manual', signal: AbortSignal.timeout(TIMEOUT), headers: { 'Content-Type': 'application/json' }, body: '{}',
    });
    if (answer.type !== 'opaqueredirect') body = await answer.json();
  } catch {
    throw new Error('The server did not answer, so nobody knows if it worked. Look again in 10 seconds.');
  }
  if (answer.ok) return shape.mark(body);
  if (answer.type === 'opaqueredirect' || answer.status === 401 || answer.status === 403) throw new Error('Your sign-in has ended. Load the page again.');
  throw new Error(`${action === 'claim' ? 'Not claimed' : 'Not given back'}. ${sentence(typeof body?.error === 'string' && body.error || 'the server gave no reason').replace(/\.$/, '')}.`);
}

const api = (key, path, shaped) => ({ key, load: () => get(path, shaped) });
const NOW = api('now', '/api/v1/now', shape.now), ME = api('me', '/api/v1/me', shape.me);

/* ---- the pages ---- */

const name = part => { try { return decodeURIComponent(part); } catch { return part; } };

/** What the address asks for: the answers that it needs, its title and how it is drawn. */
function route(path, search) {
  const [, kind, part] = /^\/([mj])\/([^/]+)$/.exec(path) || [], id = part && name(part), safe = part && encodeURIComponent(id);
  if (path === '/') {
    return { tab: '/', title: 'Now', needs: [NOW, ME], ready: a => a.now, draw: (a, ctx) => nowPage({ now: a.now, search }, ctx) };
  }
  if (path === '/use') {
    const range = readUse(search), from = useFrom(range, now()), key = `use ${range}`, asked = api(key, `/api/v1/use?from=${from}&to=${Math.floor(now())}`, shape.use);
    // The use changes slowly, and the server reads a lot of data for it. So a good answer stays for some minutes.
    const load = async () => { const had = answers.get(key); return had?.from === from && now() - had.to < USE_AGE ? had : asked.load(); };
    return {
      tab: '/use', title: 'Use', needs: [NOW, ME, { key, load }], ready: a => a.now && answers.get(key), missing: 'The server cannot tell the use of the machines yet.',
      draw: (a, ctx) => usePage({ use: answers.get(key), now: a.now, search }, ctx),
    };
  }
  if (path === '/how') {
    return { tab: '/how', title: 'How this works', needs: [NOW, ME], ready: () => true, draw: (a, ctx) => howPage({ now: a.now }, ctx) };
  }
  if (path === '/jobs') {
    const filters = readFilters(search), key = `jobs ${new URLSearchParams({ ...filters, sort: '' })}`;
    const load = async () => {
      const first = await jobsFrom(filters, null), had = answers.get(key);
      if (first.before == null || !had) return first;
      const jobs = mergeJobs(first.jobs, had.jobs);
      return { ...first, jobs, before: jobs.length > first.jobs.length ? had.before : first.before };
    };
    return {
      tab: '/jobs', title: 'Jobs', needs: [NOW, ME, { key, load }], list: key, ready: a => a.now && a.me,
      draw: (a, ctx) => jobsPage({ list: answers.get(key), now: a.now, me: a.me, search }, ctx),
    };
  }
  if (kind === 'j') {
    return {
      tab: '/jobs', title: id, needs: [NOW, ME, api(path, `/api/v1/jobs/${safe}`, shape.job)], ready: () => answers.get(path), missing: `No job has the number ${id}.`,
      draw: (a, ctx) => jobPage({ job: answers.get(path), now: a.now }, ctx),
    };
  }
  if (kind === 'm') {
    const range = readRange(search, now()), span = `${path} ${range.name || search}`, to = Math.min(range.to, now());
    const ask = `from=${Math.floor(range.from)}&to=${Math.floor(to)}`, points = Math.min(600, Math.max(60, Math.round(innerWidth / 4)));
    return {
      tab: path, title: id, ready: () => answers.get(path), missing: `No machine has the name ${id}.`,
      needs: [NOW, ME, api(path, `/api/v1/machines/${safe}`, shape.machine), ...(range.from < now() ? [api(`load ${span}`, `/api/v1/machines/${safe}/load?${ask}&points=${points}`, shape.load),
        api(`jobs ${span}`, `/api/v1/jobs?machine=${safe}&${ask}&limit=500`, shape.jobs)] : [])],
      draw: (a, ctx) => {
        const machine = held(answers.get(path)), load = answers.get(`load ${span}`), jobs = answers.get(`jobs ${span}`);
        return machinePage({ machine, load: load?.t && load, jobs: jobs?.jobs || machine.jobs || [], search }, ctx);
      },
    };
  }
  return { title: 'Not found', needs: [NOW, ME], ready: () => ({ missing: true }), missing: 'This page does not exist.' };
}
const here = () => route(location.pathname, location.search);

function banner() {
  if (!trouble) return null;
  const last = server ? ` The page shows the data from ${clock(server.at)}.` : '';
  return h('p', { class: 'trouble', role: 'alert', key: 'trouble' }, trouble === 'signin'
    ? ['Your sign-in has ended.', last, ' ', h('button', { class: 'plainbutton', onclick: () => location.reload() }, 'Sign in again')]
    : ['The server does not answer.', last, ' It is asked again each 10 seconds.']);
}

function header(page, data) {
  const machines = (data.now?.machines || []).filter(m => m.collector !== 'none'), q = page.tab === '/jobs' ? readFilters(location.search).q : '';
  const tab = (href, text) => h('a', { key: href, href, 'aria-current': page.tab === href ? 'page' : null }, text);
  return h('header', { key: 'header' },
    h('a', { class: 'skip', href: '#main' }, 'Go to the content'), h('a', { class: 'name', href: '/' }, h('img', { src: '/logo.svg', alt: 'LHR Autonomous', width: '105', height: '32' }), 'Machines'),
    h('nav', { 'aria-label': 'Pages', after: showTab }, tab('/', 'Now'), tab('/jobs', 'Jobs'), tab('/use', 'Use'), machines.map(m => tab(`/m/${encodeURIComponent(m.name)}`, m.name))),
    h('form', { role: 'search', onsubmit: e => { e.preventDefault(); go(`/jobs?${new URLSearchParams({ q: e.target.elements.q.value.trim() })}`); } },
      h('input', { name: 'q', type: 'search', 'aria-label': 'Find a job, person or folder', placeholder: 'Find a job, person or folder', value: q || '' })),
    h('a', { class: 'how-link', href: '/how', 'aria-current': page.tab === '/how' ? 'page' : null }, 'How this works'),
    h('span', { class: 'me' }, data.me?.person || data.me?.email));
}

/** On a phone the row of pages is longer than the screen. Show the open page, but leave it where a person moves it. */
let tabShown = null;
function showTab(nav) {
  const open = nav.querySelector('[aria-current]');
  if (!open || tabShown === open) return;
  tabShown = open;
  nav.scrollLeft = Math.max(0, open.offsetLeft + open.offsetWidth - nav.offsetLeft - nav.clientWidth / 2);
}

/** A machine with what the reader did a moment ago, until the server says it too. */
const held = m => m.mark ? { ...m, mark: newerMark(m.mark, claims.get(m.name)?.mark) } : m;

const ageText = () => server ? `Austin time, updated ${duration((performance.now() - server.here) / 1000)} ago` : 'Austin time';

const canvas = document.createElement('canvas').getContext('2d'), widths = new Map();
let textScale = 0;
function measure(text) {
  if (!widths.has(text)) widths.set(text, canvas.measureText(text).width);
  return widths.get(text);
}

function draw() {
  try {
    show();
  } catch (fault) {
    // A fault in one page must not stop the updates, and the next answer can be a good one.
    console.error(fault);
    render(root, [h('main', { key: 'fault' }, h('h1', null, 'This page has a fault'), h('p', { class: 'empty' }, 'The site cannot draw this data. The console of the browser says why. ', h('a', { href: '/' }, 'Go to the first page')))]);
  }
}

function show() {
  const page = here(), said = answers.get('now');
  const data = { now: said && { ...said, machines: said.machines.map(held) }, me: answers.get('me') }, ready = page.ready(data);
  const scale = parseFloat(getComputedStyle(document.documentElement).fontSize) / 16;
  if (scale !== textScale || widths.size > 5000) {
    canvas.font = `600 ${12.5 * scale}px Urbanist, "Segoe UI", sans-serif`;
    textScale = scale;
    widths.clear();
  }
  const ctx = {
    now: now(), scale, measure, small: matchMedia('(max-width: 51em)').matches, open, copied, told, go, claims, change: changeMark, tell(name) { told = name; draw(); },
    names: namesOf(data.me),
    age: h('span', { class: 'soft age', id: 'age' }, ageText()),
    pointer: opt => pointer(opt, now, go),
    toggle(key, on) { if (open.has(key) !== on) { on ? open.add(key) : open.delete(key); draw(); } },
    async copy(text) {
      await navigator.clipboard.writeText(text);
      copied = text; draw();
      setTimeout(() => { copied = null; draw(); }, 2000);
    },
    more: () => loadMore(page.list),
  };
  document.title = `${page.title}, LHR machines`;
  render(root, [
    header(page, data), patterns(), banner(),
    h('main', { id: 'main', key: location.pathname, tabindex: '-1' },
      !ready ? h('p', { class: 'empty' }, trouble ? null : 'Loading') : ready.missing ? [h('h1', null, 'Not found'), h('p', { class: 'empty' }, page.missing)] : page.draw(data, ctx)),
  ]);
}

/* ---- updates ---- */

async function update() {
  const mine = ++turn, page = here(), asked = now(), first = !server;
  clearTimeout(timer);
  const done = await Promise.allSettled(page.needs.filter(n => n !== ME || !answers.get('me')).map(async n => {
    const answer = await n.load();
    // A job or a load without a part that it needs is null.
    answers.set(n.key, answer || { missing: true });
    if (n === NOW) server = { at: answer.at ?? Date.now() / 1000, here: performance.now() };
  }));
  // A newer update is on its way, for another address.
  if (mine !== turn) return;
  // The first questions used our own clock. If it is wrong, ask for the right time.
  if (first && server && Math.abs(now() - asked) > 60) return update();
  const wrong = done.find(d => d.status === 'rejected')?.reason;
  if (wrong && !(wrong instanceof Trouble)) console.error(wrong);
  trouble = wrong ? (wrong instanceof Trouble ? wrong.message : 'silent') : null;
  draw();
  drawn = true;
  if (!document.hidden) timer = setTimeout(update, EVERY);
}

async function changeMark(name, action) {
  const { busy, done } = claims.get(name) || {};
  if (busy || done) return;
  claims.set(name, { ...claims.get(name), busy: true, error: null });
  draw();
  const own = {};
  try {
    const mark = await change(name, action);
    own.mark = action === 'claim' ? mark : { ...mark, state: 'open', person: null, reason: null, from_at: now(), until_at: null, until_kind: null, via: 'site' };
  } catch (wrong) {
    own.error = wrong.message;
  }
  claims.set(name, { ...claims.get(name), ...own, busy: false, done: true });
  draw();
  update();
  if (own.error) setTimeout(() => { claims.set(name, { ...claims.get(name), error: null }); draw(); }, 30000);
  // The button now does the opposite. So the second half of a double click must not reach it.
  setTimeout(() => { claims.set(name, { ...claims.get(name), done: false }); }, 600);
}

async function loadMore(key) {
  const list = answers.get(key);
  answers.set(key, { ...list, loading: true });
  draw();
  try {
    const next = await jobsFrom(readFilters(location.search), list.before), had = answers.get(key);
    answers.set(key, { jobs: mergeJobs(had.jobs, next.jobs), before: next.before });
  } catch (wrong) {
    answers.set(key, list);
    trouble = wrong.message;
  }
  draw();
}

let address = location.pathname + location.search;

function go(url) {
  const before = location.pathname;
  hide();
  scrolls.set(history.state?.id ?? 0, scrollY);
  history.pushState({ id: Date.now() }, '', url);
  address = location.pathname + location.search;
  draw();
  if (location.pathname !== before) {
    scrollTo(0, 0);
    document.getElementById('main').focus({ preventScroll: true });
  }
  update();
}

history.scrollRestoration = 'manual';
addEventListener('popstate', () => {
  // A link to a part of this page comes here too. The browser has already done the work.
  if (address === location.pathname + location.search) return;
  address = location.pathname + location.search;
  hide();
  draw();
  scrollTo(0, scrolls.get(history.state?.id ?? 0) || 0);
  update();
});
addEventListener('click', e => {
  const link = e.target.closest?.('a[href]'), href = link?.getAttribute('href');
  if (!href?.startsWith('/') || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  go(href);
});
addEventListener('pointerdown', e => { if (told && !e.target.closest?.('.ask')) { told = null; draw(); } });
document.addEventListener('visibilitychange', () => { if (!document.hidden) update(); });
addEventListener('resize', () => { hide(); draw(); });
// Before the first answers, a draw would show half of a page, which then jumps.
document.fonts.ready.then(() => { widths.clear(); if (drawn) draw(); });
setInterval(() => { const el = document.getElementById('age'); if (el?.firstChild) el.firstChild.data = ageText(); }, 1000);

draw();
update();
