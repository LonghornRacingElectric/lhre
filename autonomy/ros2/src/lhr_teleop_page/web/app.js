import {apply, learn, PARTS, PedalCheck, read, Sweep} from './inputs.js';
import {action, blocker, Delay, Driver, LINK_MS, old, roundTrip, SEND_MS, SLOW_MS, VIDEO_MS, words} from './drive.js';
import {keepSession, keepVideo} from './link.js';

const $ = id => document.getElementById(id);
const video = $('video');

const config = await (await fetch('config')).json();
const driver = new Driver(config);

let channel = null, state = {}, stateAt = null, busy = false;
let trips = [];         // the round trips of the last second
let frames = [];        // the times of the pictures of the last second
let delay = new Delay(), late = 0;
let pad = null, setup = null, check = new PedalCheck();
let lock = null;

// ---------------------------------------------------------------- the wheel

const stored = id => {
  try {
    return JSON.parse(localStorage.getItem(`lhr-teleop:${id}`));
  } catch {
    return null;
  }
};

// The gamepad with a setup comes first, because a computer can have more than one.
function findPad() {
  const pads = navigator.getGamepads().filter(each => each?.connected);
  const found = pads.find(each => stored(each.id)) ?? pads[0] ?? null;
  if (found?.id !== pad?.id || found?.index !== pad?.index) {
    setup = found && stored(found.id);
    check = new PedalCheck();
    if (wizard) closeWizard();
  }
  pad = found;
}

const STEPS = {
  left: ['Turn the wheel left', 'Turn it as far as you want for full steering, then back to the middle.'],
  right: ['Turn the wheel right', 'Turn it as far as you want for full steering, then back to the middle.'],
  throttle: ['Press the throttle', 'Press it all the way down, then release it.'],
  brake: ['Press the brake', 'Press it all the way down, then release it.'],
};
const ERRORS = {
  still: 'Nothing moved enough. Do it again.',
  held: 'It is not back yet. Do it again, and go all the way back.',
  side: 'That was the same side as before. Turn it to the other side.',
};
let wizard = null;

function openWizard() {
  driver.letGo();
  wizard = {step: 0, found: {}, sweep: new Sweep(pad)};
  $('error').textContent = '';
  $('setup').hidden = false;
  showStep();
  $('next').focus();
}

function closeWizard() {
  wizard = null;
  $('setup').hidden = true;
}

function showStep() {
  const [title, text] = STEPS[PARTS[wizard.step]];
  $('step').textContent = `${wizard.step + 1} of ${PARTS.length}`;
  $('ask').textContent = title;
  $('how').textContent = text;
}

function nextStep() {
  const part = PARTS[wizard.step];
  const found = wizard.sweep.result(part, wizard.found);
  wizard.sweep = new Sweep(pad);
  $('error').textContent = found.error ? ERRORS[found.error] : '';
  if (found.error) return;
  wizard.found = learn(wizard.found, part, found);
  wizard.step += 1;
  if (wizard.step < PARTS.length) return showStep();
  setup = wizard.found;
  localStorage.setItem(`lhr-teleop:${pad.id}`, JSON.stringify(setup));
  check = new PedalCheck();
  closeWizard();
}

// ---------------------------------------------------------------- the control

// The longest round trip of the last second.
function longestTrip() {
  const now = performance.now();
  trips = trips.filter(({at}) => now - at < LINK_MS);
  return trips.length ? Math.max(...trips.map(each => each.ms)) : null;
}

function facts() {
  const values = pad && read(pad);
  const input = pad && setup && !wizard ? apply(setup, values) : null;
  if (input) check.add(input);
  if (wizard) wizard.sweep.add(values);
  return {
    now: performance.now(), stateAt, videoAt: frames.at(-1) ?? null, late, input,
    trip: longestTrip(), checked: check.done, visible: document.visibilityState === 'visible',
  };
}

async function takeControl() {
  if (!driver.take(facts())) return;
  // The pedals do not keep the screen on.
  lock ??= await navigator.wakeLock?.request('screen').catch(() => null);
}

function step() {
  findPad();
  const seen = facts();
  const message = driver.step(seen);
  // A command that has to wait here is old when it leaves. The next one is 33 ms away.
  if (channel?.readyState === 'open' && channel.bufferedAmount === 0) channel.send(JSON.stringify(message));
  show(seen);
}

// ---------------------------------------------------------------- the screen

const text = (id, value) => { if ($(id).textContent !== value) $(id).textContent = value; };
const BUTTON = {setup: 'Set up the wheel', take: 'Take control', release: 'Stop and release'};
const percent = value => `${(value * 100).toFixed(1)}%`;

function show(seen) {
  const {input, now, trip} = seen;
  const why = blocker(seen);
  const linked = why !== 'link';
  const [tone, title, hint] = words({
    why, busy, holds: driver.holds, state, setUp: Boolean(setup), wheel: Boolean(pad)});
  $('dash').dataset.tone = tone;
  text('title', title);
  text('hint', hint);

  // Each button keeps its place, so that no other one comes under the hand of the operator.
  const does = wizard ? null : action({why, holds: driver.holds, wheel: Boolean(pad), state});
  const button = $('control');
  button.hidden = does === null;
  if (does) text('control', BUTTON[does]);
  button.className = does === 'release' ? 'quiet' : '';
  $('again').hidden = Boolean(wizard) || !setup || driver.holds;

  // The eyes are on the picture, so the reason of a stop is there too.
  $('alarm').hidden = !frames.length || !(tone === 'stop' || why === 'link');
  text('alarm', title);
  $('key').hidden = Boolean(wizard) || !input || !['ready', 'wait'].includes(tone);
  for (const part of ['throttle', 'brake']) $(`${part}-good`).hidden = why !== 'pedals' || !check.good[part];
  if (wizard) $('travel').style.width = percent(wizard.sweep.travel);

  const {speed} = state;
  text('speed', linked && speed !== undefined ? (Math.abs(speed) * 3.6).toFixed(1) : '–');
  text('cap', `max ${(config.max_speed * 3.6).toFixed(0)}`);

  $('throttle').style.height = percent(input?.throttle ?? 0);
  $('brake').style.height = percent(input?.brake ?? 0);
  // Left is on the left, and a positive angle turns left.
  const place = part => `${50 - 50 * part}%`;
  $('wheel').hidden = !input;
  $('wheel').style.left = place(input?.steer ?? 0);
  const turned = linked && state.steer !== undefined ? state.steer / config.max_steer : 0;
  $('turned').style.left = percent(Math.min(0.5, 0.5 - turned / 2));
  $('turned').style.width = percent(Math.abs(turned) / 2);

  text('trip', trip === null ? '–' : `${trip.toFixed(0)} ms`);
  $('trip').classList.toggle('bad', trip > SLOW_MS);
  // The newest one stays, because the age of the picture counts from it.
  frames = frames.filter((at, index) => now - at < 1000 || index === frames.length - 1);
  const rate = frames.filter(at => now - at < 1000).length;
  text('rate', frames.length ? `${rate} / s` : '–');
  $('rate').classList.toggle('bad', frames.length > 0 && rate < 10);
  $('empty').hidden = frames.length > 0;
  video.classList.toggle('old', !linked || late > VIDEO_MS || old(frames.at(-1) ?? null, now, VIDEO_MS));
}

// ---------------------------------------------------------------- start

$('control').onclick = () => {
  if (driver.holds) driver.letGo();
  else if (setup) takeControl();
  else openWizard();
};
$('again').onclick = openWizard;
$('next').onclick = nextStep;
$('cancel').onclick = closeWizard;
document.addEventListener('keydown', event => { if (event.key === 'Escape') driver.letGo(); });
// The browser slows the timers of a hidden page, so the last command goes out here.
document.addEventListener('visibilitychange', () => { lock = null; step(); });

// Only a picture that came over the link counts. Chrome also calls this for the frame that it
// shows while the video connects again.
let newest = null;
const onFrame = (now, {rtpTimestamp}) => {
  if (rtpTimestamp !== undefined && rtpTimestamp !== newest) {
    frames.push(performance.now());
    late = delay.add(performance.now(), rtpTimestamp);
  }
  newest = rtpTimestamp;
  video.requestVideoFrameCallback(onFrame);
};
video.requestVideoFrameCallback(onFrame);

keepSession({
  onChannel: open => { channel = open; },
  onState: ({echo, ...car}) => {
    const now = performance.now();
    // Without order, an old state can come after a newer one.
    if (echo && trips.length && echo.t < trips.at(-1).t) return;
    state = car;
    stateAt = now;
    const ms = roundTrip(now, echo);
    if (ms !== null) trips.push({at: now, t: echo.t, ms});
  },
  good: () => stateAt !== null && performance.now() - stateAt < LINK_MS,
  failed: error => { busy = error?.status === 409; },
});
keepVideo(config.video, {
  // The pictures of each connection count their time from another zero.
  onTrack: track => { video.srcObject = new MediaStream([track]); delay = new Delay(); },
  good: () => frames.length > 0 && performance.now() - frames.at(-1) < 1000,
});
setInterval(step, SEND_MS);
