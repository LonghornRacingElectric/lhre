/* core.js: menu, contents list, tooltip, videos, small builders. No framework, no tracking. */
const $ = (q, r = document) => r.querySelector(q), $$ = (q, r = document) => [...r.querySelectorAll(q)];
const calm = matchMedia('(prefers-reduced-motion: reduce)');
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const NS = 'http://www.w3.org/2000/svg';
const redraws = []; // everything that reads theme colours or the width of its box
theme.watch(() => redraws.forEach(f => f()));
document.fonts?.ready.then(() => redraws.forEach(f => f()));

function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) k === 'class' ? e.className = v : e.setAttribute(k, v);
  for (const k of kids.flat()) if (k != null) e.append(k);
  return e;
}
function s(tag, attrs = {}, text) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) e.setAttribute(k, v);
  if (text != null) e.textContent = text;
  return e;
}
const fmt = (v, d = 0) => v == null || v === '' ? '\u2013' : Number(v).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });

/* ---------- menu ---------- */
{
  const menu = $('.menu'), sheet = $('#sheet');
  const set = open => { sheet.hidden = !open; menu.setAttribute('aria-expanded', open); };
  menu.addEventListener('click', () => set(sheet.hidden));
  addEventListener('keydown', e => { if (e.key === 'Escape' && !sheet.hidden) { set(false); menu.focus(); } });
  addEventListener('click', e => { if (!sheet.hidden && !e.target.closest('.top')) set(false); });
}

/* ---------- light or dark ---------- */
{
  const button = $('.theme');
  const say = () => { button.title = `Use ${theme.isDark() ? 'light' : 'dark'} colors`; button.setAttribute('aria-label', button.title); };
  button.addEventListener('click', theme.change);
  theme.watch(say);
  say();
}

/* ---------- contents list: mark the section on screen ---------- */
{
  const links = new Map($$('.rtoc ol a').map(a => [a.getAttribute('href').slice(1), a]));
  const secs = [...links.keys()].map(i => document.getElementById(i)).filter(Boolean);
  const mark = () => {
    let now = secs[0];
    for (const x of secs) if (x.getBoundingClientRect().top < innerHeight * .35) now = x;
    links.forEach((a, i) => a.classList.toggle('on', i === now.id));
  };
  if (secs.length) { addEventListener('scroll', mark, { passive: true }); mark(); }
}

/* ---------- tooltip ---------- */
const tip = h('div', { id: 'tip', role: 'status' });
document.body.append(tip);
let tipOn = null;
function showTip(el, x, y, text = el.dataset.tip) {
  tip.textContent = text;
  tip.classList.add('on');
  tipOn = el;
  const r = tip.getBoundingClientRect();
  tip.style.left = Math.max(8, Math.min(innerWidth - r.width - 8, x - r.width / 2)) + 'px';
  tip.style.top = (y - r.height - 14 < 8 ? y + 18 : y - r.height - 14) + 'px';
}
const hideTip = () => { tip.classList.remove('on'); tipOn = null; };
addEventListener('pointermove', e => {
  const t = e.target.closest?.('[data-tip]');
  if (t) showTip(t, e.clientX, e.clientY); else if (tipOn && !e.target.closest?.('[data-near]')) hideTip();
});
addEventListener('focusin', e => { const t = e.target.closest?.('[data-tip]'); if (t) { const r = t.getBoundingClientRect(); showTip(t, r.left + r.width / 2, r.top); } });
addEventListener('focusout', hideTip);
addEventListener('scroll', () => { if (tipOn) hideTip(); }, { passive: true });

/* ---------- silent clips play while they are on screen; each has a pause button ---------- */
$$('.vid').forEach(box => {
  const v = $('video', box), b = h('button', { type: 'button' });
  let held = calm.matches;
  const word = () => { b.textContent = v.paused ? 'Play' : 'Pause'; };
  const play = () => { v.preload = 'auto'; v.play().catch(() => {}); };
  b.addEventListener('click', () => { held = !v.paused; held ? v.pause() : play(); });
  ['play', 'pause'].forEach(n => v.addEventListener(n, word));
  new IntersectionObserver(([e]) => { if (e.isIntersecting && !held) play(); else if (!e.isIntersecting) v.pause(); }, { threshold: .35 }).observe(v);
  word();
  box.append(b);
});

/* ---------- tables, legends ---------- */
function dataTable(host, head, rows, label = 'Show the numbers') {
  const num = head.map((_, i) => rows.every(r => r[i] == null || /^[\u2013\-\d.,% ]*$/.test(String(r[i]))));
  const cell = (tag, x, i, more = {}) => h(tag, { class: num[i] ? 'n' : null, ...more }, x == null || x === '' ? '\u2013' : String(x));
  const table = h('table', {},
    h('thead', {}, h('tr', {}, head.map((x, i) => cell('th', x, i, { scope: 'col' })))),
    h('tbody', {}, rows.map(r => h('tr', {}, r.map((x, i) => cell('td', x, i))))));
  host.append(h('details', { class: 'data' }, h('summary', {}, label), h('div', { class: 'scroll', tabindex: 0, role: 'region', 'aria-label': 'Data table' }, table)));
}
/* items: [colour letter a|b|c|d|m, text, 'ln' | 'pt' | undefined] */
const legend = items => h('ul', { class: 'legend' }, items.map(([c, t, kind]) => h('li', {}, h('i', { class: `f-${c} ${kind || ''}` }), t)));
