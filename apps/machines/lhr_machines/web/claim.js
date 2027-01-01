// Who may use a machine, and the one button that changes something: each member may claim a computer
// that people sit at, because team jobs give way to people there.

import { h } from './dom.js';
import { holding, statusOf } from './logic.js';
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

const SMALL = { claim: 'Claim', release: 'I\u2019m done' };
let touched = false; // the last press came from a finger

/**
 * The status of a machine in one line: [icon] [words] [until], and the button to claim it. What a
 * click does stands in a note at the button. A finger cannot hover, so its first tap only opens the note.
 * Without `ask`, there is no button.
 */
export function statusLine(m, jobs, ctx, ask = true) {
  const { icon: name, words, until } = statusOf(m, jobs, ctx.now), { action, note } = ask && m.yields && m.online !== false ? holding(m, ctx.names, 0, ctx.now) : {}, { busy, error } = ctx.claims.get(m.name) || {};
  const id = `note-${m.name}`, told = ctx.told === m.name;
  return h('div', { class: 'status' }, icon(name),
    h('span', null, [words, until].filter(Boolean).join(until?.startsWith(',') ? '' : ' ')),
    ask && (action || error) && h('span', { class: `ask${told || busy || error ? ' told' : ''}` },
      action && h('button', { class: 'small-do', 'aria-disabled': busy ? 'true' : null, 'aria-describedby': id, onpointerdown: e => { touched = e.pointerType === 'touch'; },
        onclick: () => { if (touched && !told) ctx.tell(m.name); else ctx.change(m.name, action); } }, busy ? BUTTONS[action][2] : SMALL[action]),
      h('span', { class: 'note-box', id, role: error ? 'alert' : null }, error ? [icon('failed'), error] : note)));
}
