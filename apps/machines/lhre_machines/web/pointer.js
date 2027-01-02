// What the pointer does on a chart: exact values, and on a time axis the moves of the hand.
// The line and the values stand over the page, so that an update of the page leaves them alone.
//
// A drag to the side moves the axis, and so does a wheel to the side. A wheel up or down belongs to the page.
// Two fingers, or the wheel with Ctrl, zoom at their place.

import { h, render } from './dom.js';
import { clock, pointAt, range } from './logic.js';
import { readout } from './parts.js';
import { windowOf } from './view.js';

const over = document.createElement('div');
over.className = 'over';
const line = over.appendChild(document.createElement('div')), tip = over.appendChild(document.createElement('div'));
line.className = 'line';
tip.className = 'tip';
tip.setAttribute('role', 'status');
document.body.append(over);

export function hide() {
  for (const el of [line, tip]) el.classList.remove('on');
}

const place = (el, left, top, height) => {
  for (const [name, n] of Object.entries({ left, top, height })) if (n != null) el.style.setProperty(name, `${Math.round(n)}px`);
  el.classList.add('on');
};

/** Show the words next to a point of the page, inside the window. */
function say(kids, x, y) {
  if (!kids) return tip.classList.remove('on');
  render(tip, kids);
  // Measure it at the left edge. A hidden box has no width, and at the right edge it gets narrow.
  place(tip, 0);
  const width = tip.offsetWidth, height = tip.offsetHeight, right = document.documentElement.clientWidth - 8;
  const left = x + 14 + width > right ? Math.max(8, x - 14 - width) : x + 14;
  place(tip, left, Math.max(scrollY + 8, Math.min(y + 14, scrollY + innerHeight - height - 8)));
}

/* ---- the hand on the axis ---- */

const START = 4; // pixels. A shorter move is a click
const hand = { fingers: new Map(), el: null, axis: null, from: 0, moves: false };
const secondsOf = (axis, pixels, el) => pixels / el.clientWidth * (axis.view.to - axis.view.from);
const timeAt = (axis, x, el) => axis.view.from + secondsOf(axis, x - el.getBoundingClientRect().left, el);

function begin(e, axis) {
  if (e.button !== 0) return;
  if (!hand.fingers.size) Object.assign(hand, { el: e.currentTarget, axis, from: e.clientX, moves: false });
  hand.fingers.set(e.pointerId, e.clientX);
}

addEventListener('pointermove', e => {
  const { fingers, axis, el } = hand, before = fingers.get(e.pointerId);
  if (before == null) return;
  const xs = [...fingers.values()], middle = xs.reduce((a, b) => a + b) / xs.length, wide = Math.max(...xs) - Math.min(...xs);
  if (!hand.moves && fingers.size < 2 && Math.abs(e.clientX - hand.from) < START) return;
  if (!hand.moves) {
    hand.moves = true;
    hide();
    for (const id of fingers.keys()) try { el.setPointerCapture(id); } catch { /* the finger is gone already */ }
  }
  fingers.set(e.pointerId, e.clientX);
  const now = [...fingers.values()], shift = now.reduce((a, b) => a + b) / now.length - middle, spread = Math.max(...now) - Math.min(...now);
  if (wide > 20 && spread > 20) axis.zoom(wide / spread, timeAt(axis, middle, el));
  axis.move(secondsOf(axis, -shift, el));
});
const end = e => {
  if (!hand.fingers.delete(e.pointerId) || hand.fingers.size || !hand.moves) return;
  hand.axis.settle();
  // The click after a drag must not open the job under the pointer. It comes before the next task.
  setTimeout(() => { hand.moves = false; });
};
addEventListener('pointerup', end);
addEventListener('pointercancel', end);
addEventListener('click', e => { if (hand.moves) { e.preventDefault(); e.stopPropagation(); } }, true);

function wheel(e, axis) {
  const el = e.currentTarget, unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? el.clientWidth : 1;
  const side = (e.shiftKey && !e.deltaX ? e.deltaY : e.deltaX) * unit, down = (e.shiftKey ? 0 : e.deltaY) * unit;
  if (e.ctrlKey || e.metaKey) axis.zoom(Math.exp(Math.max(-30, Math.min(30, e.deltaY * unit)) / 100), timeAt(axis, e.clientX, el));
  else if (Math.abs(side) > Math.abs(down)) axis.move(secondsOf(axis, side, el));
  else return;
  e.preventDefault();
  hide();
  axis.settle(250);
}

/**
 * The handlers of a chart. `view` has the time that it shows. `points` give the values, with `more(point)` after
 * them or `only(point)` in their place, under `title(point)` or the time of the point. With `axis`, the hand moves it.
 */
export function pointer(opt, now, axis = null) {
  const view = windowOf(opt), rect = e => e.currentTarget.getBoundingClientRect(), words = e => e.target.closest('[data-tip]')?.dataset.tip;
  const moves = axis && { ondragstart: e => e.preventDefault(), onpointerdown: e => begin(e, axis), onwheel: e => wheel(e, axis) };
  return {
    ...moves, onpointerleave: hide,
    onpointermove(e) {
      if (hand.moves) return;
      const said = words(e), box = rect(e);
      if (!opt.points) return say(said && h('p', null, said), e.pageX, e.pageY);
      const t = view.from + (e.clientX - box.left) / box.width * (view.to - view.from), point = pointAt(opt.points, t);
      place(line, e.pageX, box.top + scrollY, box.height);
      const values = point && [opt.only ? [h('b', null, opt.title ? opt.title(point) : range(point.from, point.to, now())), opt.only(point)] : readout(point, now(), opt.yields), opt.more?.(point)];
      say([said && h('p', { class: 'job' }, said), values || (!said && h('b', null, clock(t)))], e.pageX, e.pageY);
    },
  };
}
