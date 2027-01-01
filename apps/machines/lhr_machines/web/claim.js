// The computer that people sit at: who has it, and the one button that changes something.
// Team jobs give way to people there, so every member may claim it.

import { h } from './dom.js';
import { holding } from './logic.js';
import { icon } from './parts.js';

/** Class, words and words while the server works. */
const BUTTONS = { claim: ['take', 'Claim it', 'Claiming'], release: ['give', 'I\u2019m done', 'Giving it back'] };

export function claimBlock(m, jobs, ctx) {
  const running = jobs.filter(j => j.machine === m.name && ['starting', 'running'].includes(j.state)).length;
  const { who, text, action, note } = holding(m, ctx.names, running, ctx.now), { busy, error } = ctx.claims.get(m.name) || {};
  return h('div', { class: 'claim', key: 'claim' },
    h('p', { 'aria-live': 'polite' }, h('b', null, who), text),
    h('div', { class: 'act' },
      action && h('button', { class: `do ${BUTTONS[action][0]}`, 'aria-disabled': busy ? 'true' : null, onclick: () => ctx.change(m.name, action) }, BUTTONS[action][busy ? 2 : 1]),
      note && h('span', { class: 'soft' }, note)),
    error && h('p', { class: 'wrong', role: 'alert' }, icon('failed'), error));
}
