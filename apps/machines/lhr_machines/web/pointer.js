// What the pointer and the arrow keys do on a chart: exact values, and a drag that picks a time.
// The line, the picked time and the values stand over the page, so that an update of the page leaves them alone.

import { h, render } from './dom.js';
import { clock, pointAt, range, rangeQuery } from './logic.js';
import { readout } from './parts.js';

const over = document.createElement('div');
over.className = 'over';
const line = over.appendChild(document.createElement('div')), pick = over.appendChild(document.createElement('div')), tip = over.appendChild(document.createElement('div'));
line.className = 'line';
pick.className = 'pick';
tip.className = 'tip';
tip.setAttribute('role', 'status');
document.body.append(over);

let drag = null, keys = null, dragged = false;

export function hide() {
  for (const el of [line, pick, tip]) el.classList.remove('on');
  drag = keys = null;
}

const place = (el, left, top, width, height) => {
  for (const [name, n] of Object.entries({ left, top, width, height })) if (n != null) el.style.setProperty(name, `${Math.round(n)}px`);
  el.classList.add('on');
};

/** Show the words next to a point of the page, inside the window. */
function say(kids, x, y) {
  if (!kids) return tip.classList.remove('on');
  render(tip, kids);
  const width = tip.offsetWidth, height = tip.offsetHeight, right = document.documentElement.clientWidth - 8;
  const left = x + 14 + width > right ? Math.max(8, x - 14 - width) : x + 14;
  place(tip, left, Math.max(scrollY + 8, Math.min(y + 14, scrollY + innerHeight - height - 8)));
}

/**
 * The handlers of a chart. `points` from `from` to `to` give the values, with `more(point)` after them
 * or `only(point)` in their place, under `title(point)` or the time of the point. With `drag`, a picked time opens `path` with that time.
 */
export function pointer(opt, now, go) {
  const rect = e => e.currentTarget.getBoundingClientRect();
  const timeAt = (box, x) => opt.from + Math.min(1, Math.max(0, (x - box.left) / box.width)) * (opt.to - opt.from);
  const xAt = (box, t) => box.left + (t - opt.from) / (opt.to - opt.from) * box.width;
  const show = (box, t, y, words) => {
    const point = pointAt(opt.points, t), x = xAt(box, t);
    place(line, x + scrollX, box.top + scrollY, null, box.height);
    say([words && h('p', { class: 'job' }, words), point ? [opt.only ? [h('b', null, opt.title ? opt.title(point) : range(point.from, point.to, now())), opt.only(point)] : readout(point, now(), opt.yields), opt.more?.(point)] : !words && h('b', null, clock(t))], x + scrollX, y + scrollY);
  };
  const mark = (box, a, b) => place(pick, Math.min(a, b) + scrollX, box.top + scrollY, Math.abs(b - a), box.height);
  const open = (a, b) => { hide(); go(opt.path + rangeQuery(Math.min(a, b), Math.max(a, b))); };
  const words = e => e.target.closest('[data-tip]')?.dataset.tip;

  if (opt.tips) return { onpointermove: e => say(words(e) && h('p', null, words(e)), e.pageX, e.pageY), onpointerleave: hide };
  const handlers = {
    onpointermove: e => {
      const box = rect(e);
      if (drag) {
        const x = Math.min(box.right, Math.max(box.left, e.clientX));
        if (Math.abs(x - drag.x) > 6) dragged = true;
        if (dragged) mark(box, drag.x, x);
      }
      show(box, timeAt(box, e.clientX), e.clientY, words(e));
    },
    onpointerleave: () => { if (!drag) hide(); },
  };
  if (!opt.drag) return handlers;
  return {
    ...handlers,
    tabindex: '0', role: 'group', 'aria-label': opt.label,
    ondragstart: e => e.preventDefault(),
    onpointerdown: e => {
      if (e.button !== 0) return;
      dragged = false;
      drag = { x: e.clientX, t: timeAt(rect(e), e.clientX) };
    },
    onpointerup: e => {
      if (!drag) return;
      const from = drag.t, to = timeAt(rect(e), e.clientX);
      drag = null;
      if (dragged) open(from, to);
    },
    onblur: hide,
    onkeydown: e => {
      const box = rect(e), step = (opt.points[0] ? opt.points[0].to - opt.points[0].from : (opt.to - opt.from) / 100) * (e.ctrlKey ? 10 : 1);
      if (e.target !== e.currentTarget) return;
      if (e.key === 'Escape') return hide();
      if (e.key === 'Enter' && keys?.start != null) return open(keys.start, keys.t);
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      e.preventDefault();
      const before = keys?.t ?? Math.min(opt.to, now()), t = Math.min(opt.to, Math.max(opt.from, before + (e.key === 'ArrowLeft' ? -step : step)));
      keys = { t, start: e.shiftKey ? keys?.start ?? before : null };
      if (keys.start != null) mark(box, xAt(box, keys.start), xAt(box, t)); else pick.classList.remove('on');
      show(box, t, box.top + 40);
    },
  };
}

addEventListener('pointerup', () => { if (drag) hide(); });
// The click after a drag must not open the job under the pointer.
addEventListener('click', e => { if (dragged) { dragged = false; e.preventDefault(); e.stopPropagation(); } }, true);
