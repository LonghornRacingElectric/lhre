// When the page sends commands, and what it tells the operator. No browser parts are in here,
// so that Node can test it.

// The first values. The drives with a delay (#440) and the real link (#443) give better ones.
export const SEND_MS = 33;
// teleop_page sends its state each 100 ms.
export const LINK_MS = 1000;
// The camera sends a picture each 33 ms. At 5 km/h, the car drives 0.7 m in this time. The
// same limit counts for a picture that comes late.
export const VIDEO_MS = 500;
// The page warns about a round trip above the first limit, and it stops the car above the second.
export const SLOW_MS = 300;
export const TRIP_MS = 500;

export const old = (time, now, limit) => time === null || now - time > limit;

// What keeps the car from the operator, the first one that applies. null means nothing.
//   now, stateAt, videoAt: times in ms, or null for never
//   late: from Delay, in ms
//   trip: the longest round trip of the last second in ms, or null
//   input: from apply(), or null without a wheel or its setup
export function blocker({now, stateAt, videoAt, late, trip, input, checked, visible}) {
  if (old(stateAt, now, LINK_MS)) return 'link';
  if (!visible) return 'hidden';
  if (!input) return 'wheel';
  if (!checked) return 'pedals';
  if (old(videoAt, now, VIDEO_MS)) return 'video';
  if (late > VIDEO_MS) return 'late';
  if (trip > TRIP_MS) return 'slow';
  return null;
}

// How much later a picture comes than the fastest one of its connection. A link that is too slow
// holds the pictures back: they still come, but each one is older than the one before. Each
// picture has a time on the clock of the car, so a delay from the start does not show. The round
// trip shows that one.
export class Delay {
  constructor() {
    this.last = null;
  }

  // now in ms, stamp in 1/90 ms. Returns the delay in ms.
  add(now, stamp) {
    // The stamp has 32 bits and starts anywhere, so only its steps count.
    const sent = this.last ? this.last.sent + ((stamp - this.last.stamp) | 0) / 90 : 0;
    const took = now - sent;
    // The clocks of two computers drift apart by less than 0.1 ms each second.
    const least = this.last ? Math.min(took, this.last.least + (now - this.last.now) / 10000) : took;
    this.last = {now, stamp, sent, least};
    return took - least;
  }
}

// The picture and the link come back by themselves, and then the pedal must go up before the car moves. After
// everything else, the operator must look at the page and take control again.
const COMES_BACK = ['video', 'late', 'slow'];

export class Driver {
  constructor({max_speed, max_steer}) {
    this.maxSpeed = max_speed;
    this.maxSteer = max_steer;
    this.holds = false;
    this.last = null;
  }

  // The operator takes control. It works only when nothing is in the way.
  take(facts) {
    this.holds = blocker(facts) === null;
    return this.holds;
  }

  letGo() {
    this.holds = false;
  }

  // The next message for the car. Without a command in it, teleop_bridge stops the car.
  step(facts) {
    const why = blocker(facts);
    if (why && !COMES_BACK.includes(why)) this.holds = false;
    if (this.holds && !why) {
      const {steer, throttle, brake} = facts.input;
      this.last = {speed: brake > 0 ? 0 : throttle * this.maxSpeed, steer: steer * this.maxSteer};
      return {t: facts.now, ...this.last};
    }
    // One last command stops the car at once. If it gets lost, teleop_bridge stops the car.
    const stop = this.last && {speed: 0, steer: this.last.steer};
    this.last = null;
    return {t: facts.now, ...stop};
  }
}

// How long a message to the car and back needs, without the time that it waited there.
export const roundTrip = (now, echo) => echo ? Math.max(0, now - echo.t - echo.held) : null;

// What the button does now. null means that there is no button.
export function action({why, holds, wheel, state}) {
  if (holds) return 'release';
  if (why === 'wheel' && wheel) return 'setup';
  return why === null && state.selected === 'teleop' && state.mission !== 'EMERGENCY' ? 'take' : null;
}

const FAULT = fault => fault && fault !== 'NONE' ? `Fault:\u00a0${fault}.` : '';
const LIFT = 'The car stops. Release the throttle.';

// The words and the color for one moment.
//   tone: 'off' grey, 'ready' blue, 'wait' orange, 'drive' green, 'stop' red
export function words({why, busy, holds, state, setUp, wheel}) {
  if (busy) return ['off', 'Another page has control', 'Close it there. This page tries again by itself.'];
  if (why === 'link') return ['off', 'No link to the car', 'The car stops. This page tries again by itself.'];
  const {mission, selected, bridge, fault} = state;
  if (mission === 'EMERGENCY') return ['stop', 'Emergency stop', `Release the throttle. The crew must reset the car. ${FAULT(fault)}`.trim()];
  if (why === 'hidden') return ['off', 'Page is hidden', 'Go back to this page.'];
  if (why === 'wheel') {
    if (!wheel) return ['off', 'No wheel', 'Connect the wheel and press one of its buttons.'];
    if (!setUp) return ['off', 'New wheel', 'Show this page the wheel and the pedals.'];
  }
  if (why === 'pedals') return ['off', 'Check the pedals', 'Press each pedal all the way down, then release it.'];
  // Red means that the car stops for the operator. Without control, nothing stops.
  if (why === 'video') return holds ? ['stop', 'Picture stopped', LIFT] : ['off', 'No picture', 'Wait for the camera.'];
  if (why === 'late') return holds ? ['stop', 'Picture is late', LIFT] : ['off', 'Picture is late', 'The link is too slow for the video.'];
  if (why === 'slow') return holds ? ['stop', 'Link is too slow', LIFT] : ['off', 'Link is too slow', `The round trip must be below ${TRIP_MS} ms.`];
  if (selected !== 'teleop') return [holds ? 'wait' : 'ready', 'Teleop is not selected', 'Ask the crew to select the mission teleop.'];
  if (!holds) return ['ready', 'Ready to drive', 'Keep your feet off the pedals and take control.'];
  if (bridge === 'RELEASE_PEDAL') return ['wait', 'Release the throttle', 'Then press it again to drive.'];
  if (bridge === 'LATE_COMMAND') return ['stop', 'Link is too slow', LIFT];
  if (mission === 'DRIVING' && bridge === 'DRIVING') return ['drive', 'Driving', 'The brake pedal stops the car.'];
  if (mission === 'READY') return ['wait', 'Wait for the go', 'The crew starts the car. Keep your feet off the pedals.'];
  if (mission === 'OFF') return ['wait', 'Car is off', `${FAULT(fault)} It gets ready when its checks pass.`.trim()];
  return ['wait', 'You have control', 'The car does not follow yet.'];
}
