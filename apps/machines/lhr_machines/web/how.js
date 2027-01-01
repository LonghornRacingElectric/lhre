// "How this works", for each member of the team, also for those who never start a job here.

import { h } from './dom.js';
import { claimBlock } from './claim.js';
import { icon, pill } from './parts.js';

const SKILL = 'https://github.com/LonghornRacingElectric/lhre/blob/main/docs/skills/run-on-team-machines/SKILL.md';

/* ---- the strip: four small screens ---- */

const windowOpen = h('g', null,
  h('rect', { class: 'd-window', x: 24, y: 20, width: 108, height: 70, rx: 3 }), h('path', { class: 'd-title', d: 'M24 23a3 3 0 0 1 3-3h102a3 3 0 0 1 3 3v6H24z' }),
  h('path', { class: 'd-wing', d: 'M44 66C64 48 92 42 116 50C96 56 70 62 44 66z' }));
const bar = (...kids) => h('g', null, h('rect', { class: 'd-bar', x: 4, y: 100, width: 192, height: 10 }), kids);
const SCREENS = {
  idle: [bar()],
  jobs: [h('rect', { class: 'd-notice', x: 4, y: 4, width: 192, height: 106 }),
    h('text', { class: 'd-big', x: 18, y: 36 }, 'Move the mouse'), h('text', { class: 'd-big', x: 18, y: 52 }, 'to use this computer'),
    Array.from({ length: 24 }, (_, i) => h('rect', { class: i < 18 ? 'd-busy' : 'd-rest', x: 18 + (i % 12) * 9, y: 72 + Math.floor(i / 12) * 9, width: 7, height: 7, rx: 1 }))],
  moved: [windowOpen, bar(), h('g', null, h('rect', { class: 'd-card', x: 104, y: 56, width: 86, height: 40, rx: 3 }), h('path', { class: 'd-edge', d: 'M104 56h86v3h-86z' }),
    h('text', { class: 'd-small', x: 111, y: 72 }, 'It is yours'), h('path', { class: 'd-names', d: 'M111 80h20v8h-20zM135 80h20v8h-20zM159 80h20v8h-20z' })),
  h('path', { class: 'd-arrow', d: 'M82 62l0 17l4.2-4l3 7l3.4-1.5l-3-6.8l5.9-.3z' })],
  yours: [windowOpen, bar(h('rect', { class: 'd-icon', x: 172, y: 101.5, width: 7, height: 7, rx: 1.5 }))],
};
const screen = name => h('svg', { class: 'screen', viewBox: '0 0 200 132', 'aria-hidden': 'true' },
  h('path', { class: 'd-stand', d: 'M86 114h28l4 14H82z' }), h('rect', { class: 'd-frame', x: 1, y: 1, width: 198, height: 112, rx: 5 }), h('rect', { class: 'd-desk', x: 4, y: 4, width: 192, height: 106 }), SCREENS[name]);

const STRIP = [
  ['idle', 'Nobody uses it', 'No mouse, no keyboard and no busy program for 30 minutes.'],
  ['jobs', 'Team jobs run', 'A notice fills the screen, so that everybody sees it.'],
  ['moved', 'You move the mouse', 'The notice is gone at once, and the jobs pause.'],
  ['yours', 'It is yours', 'You pick your name, and the jobs stop.'],
];

/* ---- the text ---- */

const part = (title, ...kids) => h('section', null, h('h3', null, title), kids);
const p = (...kids) => h('p', null, kids);
const channel = name => h('span', { class: 'nb' }, name);
const quote = text => `\u201c${text}\u201d`;

const beam = (machine, jobs, ctx) => h('section', null, h('h2', null, 'The Beam machine'),
  p('This is the Windows workstation in the office. People come first on it. Team jobs run there only while nobody uses it.'),
  h('ol', { class: 'strip4' }, STRIP.map(([name, title, text]) => h('li', { key: name }, screen(name), h('b', null, title), h('span', { class: 'soft' }, text)))),
  h('div', { class: 'parts' },
    part('When you want it', h('ol', { class: 'steps12' },
      h('li', null, 'Move the mouse. Your screen is there again, as it was.'), h('li', null, 'Pick your name on the small card. Now the computer is yours.')),
    p(`Are you not there yet? Claim it ${machine ? 'with the button below' : 'on this site'}, or post ${quote('@your name on')} in `, channel('#beam-machine'), '.'),
    machine && claimBlock(machine, jobs, ctx)),
    part('What happens to the team jobs', p('They pause at once, and then they stop. Your files and your open programs are not touched.'),
      p('Did you only bump the desk? Then do nothing. The jobs go on after 5 minutes.')),
    part('When you leave', p(`Click ${quote('I\u2019m done')} on the small icon near the clock${machine ? ', use the button here' : ''}, or post ${quote('off')} in `, channel('#beam-machine'), '.')),
    part(quote('Are you still using this computer?'), p('The computer asks this after 30 minutes without mouse, keyboard or a busy program, and counts down 5 minutes. Move the mouse to keep it.'),
      p('If nobody answers, your claim ends, and ', channel('#beam-machine'), ' says that it timed out. Your programs stay open. You can take the computer back at any time.')),
    part('A simulation that runs overnight', p('It is never disturbed. While it works, the computer counts as used, also when nobody is there.'),
      h('p', { class: 'soft' }, 'The computer sees this when your program keeps one CPU thread busy or uses the graphics card.'))));

const swatch = name => h('i', { class: `sw ${name}` });
const READ = [
  [[pill('AP')], h('b', null, 'Each bar'), ' reads in the same order: how it goes, who, what, and how much time. Hold the mouse over it to see all of it.'],
  [[swatch('f-run'), swatch('hatch-next')], h('b', null, 'Blue'), ' is a job that somebody announced here. Stripes are the time that it still needs, as an estimate.'],
  [[icon('look'), icon('failed')], h('b', null, 'Amber'), ' needs a look: work that nobody announced, a job past its end, a full disk. ', h('b', null, 'Red'), ' means that something failed.'],
  [[swatch('f-done'), swatch('f-calm')], h('b', null, 'Pale blue and grey'), ' need nothing: a job that ended or waits, and people\u2019s own programs.'],
  [[icon('exclusive'), icon('reserved')], h('b', null, 'Open'), ': anyone may start jobs. ', h('b', null, 'Claimed'), ' or ', h('b', null, 'reserved'), ': one person has it. ', h('b', null, 'Exclusive'), ': it does one thing only. ', h('b', null, 'Closed'), ': do not use it.'],
];

export function howPage({ now }, ctx) {
  const machine = now?.machines.find(m => m.yields);
  return h('div', { class: 'how' },
    h('div', null, h('h1', null, 'How this works'),
      h('p', { class: 'lead' }, 'Simulations and tests for our cars take hours. They run day and night on computers that would sit idle. So we share the computers, and results come sooner.'),
      p('One piece of this work is called a job. This site shows each computer, the jobs on it, who started them, and when they end. ', h('a', { href: '/use' }, 'Use'), ' shows how much of the time our computers work, and how much they wait.'),
      beam(machine, now?.jobs || [], ctx)),
    h('div', { class: 'side' },
      h('section', null, h('h2', null, 'How to read this site'), h('ul', { class: 'read' }, READ.map(([marks, ...text], i) => h('li', { key: i }, h('span', { class: 'marks', 'aria-hidden': 'true' }, marks), h('span', null, text))))),
      h('section', null, h('h2', null, 'Whom to ask'), h('dl', { class: 'asklist' },
        h('dt', null, '#beam-machine'), h('dd', null, 'The Beam machine, and who has it.'),
        h('dt', null, '#jobs-log'), h('dd', null, 'The jobs. Each start, end and failure is posted there.'))),
      h('section', null, h('h2', null, 'Do you want to start jobs?'), p('Read ', h('a', { href: SKILL }, 'Run work on a team machine'), ' on GitHub.'))));
}
