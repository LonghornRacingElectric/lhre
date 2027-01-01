// The wheel and the pedals: which control of the gamepad is which, and what it says.
//
// Each wheel has its own order of axes, so the operator shows each control once. A gamepad
// is one list of numbers here: first the axes, then the buttons.

export const PARTS = ['left', 'right', 'throttle', 'brake'];

// A pedal counts as released in the first 5% of its travel, and as fully down in the last 5%.
const PEDAL_DEAD = 0.05;
// The smallest movement that shows a control. A wheel of 900 degrees that turns by 90 degrees
// moves its axis by 0.2.
const LEAST = {left: 0.1, right: 0.1, throttle: 0.3, brake: 0.3};

export const read = pad => [...pad.axes, ...pad.buttons.map(button => button.value)];

// What the controls did in one step of the setup. The operator moves one of them to its end
// and back. The step starts at the values of this moment, and not at the next look at the wheel.
export class Sweep {
  constructor(pad) {
    this.axes = pad.axes.length;
    this.seen = [];
    this.add(read(pad));
  }

  add(values) {
    values.forEach((value, index) => {
      const seen = this.seen[index] ??= {first: value, low: value, high: value, last: value};
      seen.low = Math.min(seen.low, value);
      seen.high = Math.max(seen.high, value);
      seen.last = value;
    });
  }

  // How far the control that moves most is from its start, from 0 to 1. A control goes from -1 to 1.
  get travel() {
    const far = this.seen.filter(({low, high}) => low >= -1.01 && high <= 1.01)
      .map(({first, last}) => Math.abs(last - first));
    return Math.min(1, Math.max(0, ...far));
  }

  // {index, rest, end} of the control that moved most, or {error}.
  result(part, setup = {}) {
    const steers = part === 'left' || part === 'right';
    let best = null;
    this.seen.forEach(({first, low, high, last}, index) => {
      const axis = index < this.axes;
      // A hat switch is an axis with values outside -1 to 1.
      if (low < -1.01 || high > 1.01 || (steers && !axis)) return;
      if (part === 'right' ? index !== setup.steer.index : !steers && index === setup.steer.index) return;
      const end = high - last >= last - low ? high : low;
      const size = Math.abs(end - last);
      // One axis can be both pedals, one to each side.
      const used = part === 'brake' && index === setup.throttle.index
        && (end - last) * (setup.throttle.end - setup.throttle.rest) > 0;
      if (size < LEAST[part] || used) return;
      // A pedal can also be a button with a value, but a pressed key must not hide an axis. The
      // axes come first.
      if (!best || (axis === best.axis && size > best.size)) {
        best = {axis, size, index, rest: last, end, back: Math.abs(last - first) <= size / 4};
      }
    });
    if (!best) return {error: 'still'};
    // Without the way back, the two ends change places, and a released pedal means full speed.
    if (!best.back) return {error: 'held'};
    const {index, rest, end} = best;
    if (part === 'right' && (end - rest) * (setup.steer.end - setup.steer.rest) > 0) return {error: 'side'};
    return {index, rest, end};
  }
}

// The setup with one more step in it. left comes first.
export function learn(setup, part, found) {
  if (part === 'left') return {steer: found};
  // The straight position is the newer one.
  if (part === 'right') return {...setup, steer: {...setup.steer, rest: found.rest, right: found.end}};
  return {...setup, [part]: found};
}

const clamp = (value, low, high) => Math.min(Math.max(value, low), high);

function pedal(value, {rest, end}) {
  const pressed = (value - rest) / (end - rest);
  return clamp((pressed - PEDAL_DEAD) / (1 - 2 * PEDAL_DEAD), 0, 1);
}

// {steer, throttle, brake}: steer from -1 to 1 with left positive, pedals from 0 to 1.
// null when the gamepad does not have these controls.
export function apply(setup, values) {
  const [steer, throttle, brake] = [setup.steer, setup.throttle, setup.brake].map(part => values[part.index]);
  if (![steer, throttle, brake].every(Number.isFinite)) return null;
  const {rest, end, right} = setup.steer;
  const left = (steer - rest) / (end - rest);
  return {
    steer: left > 0 ? Math.min(left, 1) : 0 - clamp((steer - rest) / (right - rest), 0, 1),
    throttle: pedal(throttle, setup.throttle),
    brake: pedal(brake, setup.brake),
  };
}

// The operator presses each pedal once before the first drive. Until a pedal moves, the browser
// can give 0 for it, which is half of its travel. It also shows a pedal with the wrong ends.
export class PedalCheck {
  constructor() {
    this.pressed = {throttle: false, brake: false};
    this.good = {throttle: false, brake: false};
  }

  add(input) {
    for (const part of ['throttle', 'brake']) {
      if (input[part] > 0.9) this.pressed[part] = true;
      if (input[part] === 0 && this.pressed[part]) this.good[part] = true;
    }
  }

  get done() {
    return this.good.throttle && this.good.brake;
  }
}
