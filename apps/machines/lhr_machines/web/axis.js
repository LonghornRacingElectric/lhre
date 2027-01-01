// The tools over a time axis. Each one is a link or a field, so they work with the keys too.

import { h } from './dom.js';
import { fromField, range, toField } from './logic.js';
import { LENGTHS, follow, isPast, tools, viewQuery } from './view.js';
import { icon } from './parts.js';

const BUTTONS = ['3h', '6h', '12h', '24h', '7d'];

const sameLength = (length, { from, to }) => Math.abs(to - from - LENGTHS[length][1] - LENGTHS[length][2]) < 120;

/** `path` is the page, and `usual` is the length that it shows without a time in its address. */
export function axisTools(view, { path, usual }, ctx) {
  const to = tools(view, ctx.now), link = target => path + viewQuery(target, usual), past = isPast(view, ctx.now);
  const tool = (target, name, sign) => h('a', { ...(target ? { href: link(target) } : { 'aria-disabled': 'true' }), 'aria-label': name, title: name }, icon(sign));
  return h('div', { class: 'tools', key: 'tools' },
    h('nav', { class: 'seg signs', 'aria-label': 'Move the time' }, tool(to.earlier, 'Earlier', 'left'), tool(to.later, 'Later', 'right')),
    h('nav', { class: 'seg signs', 'aria-label': 'Zoom' }, tool(to.out, 'Show a longer time', 'minus'), tool(to.in, 'Show a shorter time', 'plus')),
    h('nav', { class: 'seg', 'aria-label': 'Length of the time' }, BUTTONS.map(length =>
      h('a', { key: length, href: link(follow(length, ctx.now)), 'aria-current': length === view.length || (!view.length && sameLength(length, view)) ? 'true' : null }, LENGTHS[length][0]))),
    h('label', { class: 'from' }, 'From ', h('input', { type: 'datetime-local', title: 'Go to a date and a time', value: view.length ? '' : toField(view.from), max: toField(ctx.now),
      onchange: e => { const from = fromField(e.target.value); if (from != null) ctx.go(link({ length: null, from, to: from + view.to - view.from })); } })),
    !view.length && h('a', { class: 'to-now', href: path }, 'Back to now'),
    // There is always a text, so that the charts do not move down when the first move brings one.
    h('p', { class: past ? 'past' : 'soft', 'aria-live': 'polite' }, view.length ? 'Drag the chart to the side to see the past.' : past
      ? [h('b', null, `The chart shows the past: ${range(view.from, view.to, ctx.now)}.`), ' All else is from now.'] : range(view.from, view.to, ctx.now)));
}
