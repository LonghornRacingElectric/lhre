import {test} from 'node:test';
import assert from 'node:assert/strict';
import {action, blocker, Delay, Driver, LINK_MS, roundTrip, SEND_MS, SLOW_MS, TRIP_MS, VIDEO_MS, words} from '../web/drive.js';

const CONFIG = {max_speed: 1.4, max_steer: 0.4};
const INPUT = {steer: 0.5, throttle: 0.5, brake: 0};
const NOW = 100000;
const facts = changes => ({
  now: NOW, stateAt: NOW - 50, videoAt: NOW - 20, late: 0, trip: 40, input: INPUT, checked: true, visible: true, ...changes});
const DRIVES = {t: NOW, speed: 0.7, steer: 0.2};

// Everything that keeps the car from the operator.
const BLOCKS = [
  ['link', {stateAt: NOW - LINK_MS - 1}],
  ['link', {stateAt: null}],
  ['hidden', {visible: false}],
  ['wheel', {input: null}],
  ['pedals', {checked: false}],
  ['video', {videoAt: NOW - VIDEO_MS - 1}],
  ['video', {videoAt: null}],
  ['late', {late: VIDEO_MS + 1}],
  ['slow', {trip: TRIP_MS + 1}],
];

function driving() {
  const driver = new Driver(CONFIG);
  assert.equal(driver.take(facts()), true);
  assert.deepEqual(driver.step(facts()), DRIVES);
  return driver;
}

test('nobody drives before they take control', () => {
  const driver = new Driver(CONFIG);
  assert.deepEqual(driver.step(facts()), {t: NOW});
  assert.deepEqual(driving().step(facts()), DRIVES);
});

test('the limits of age still count as good', () => {
  assert.equal(blocker(facts({stateAt: NOW - LINK_MS, videoAt: NOW - VIDEO_MS, late: VIDEO_MS, trip: TRIP_MS})), null);
});

// How far the car drives without a good link depends on these times, so their numbers are here again.
test('how old the state, the picture and the round trip may be', () => {
  const blocks = ms => [{stateAt: NOW - ms}, {videoAt: NOW - ms}, {late: ms}, {trip: ms}]
    .map(change => blocker(facts(change)));
  assert.deepEqual(blocks(500), [null, null, null, null]);
  assert.deepEqual(blocks(510), [null, 'video', 'late', 'slow']);
  assert.deepEqual(blocks(1010), ['link', 'video', 'late', 'slow']);
  // The operator sees a slow link before it stops the car.
  assert.equal(SLOW_MS, 300);
  // teleop_bridge stops the car after 250 ms without a command. A few lost ones must not do that.
  assert.ok(5 * SEND_MS < 250);
});

test('a page that just opened has no link yet', () => {
  assert.equal(blocker(facts({now: 100, stateAt: null, videoAt: null})), 'link');
  assert.equal(blocker(facts({now: 100, stateAt: 90, videoAt: null})), 'video');
});

for (const [why, change] of BLOCKS) {
  test(`${why} ${JSON.stringify(change)}: one stop, and then silence`, () => {
    assert.equal(blocker(facts(change)), why);
    const driver = driving();
    const comesBack = ['video', 'late', 'slow'].includes(why);
    assert.deepEqual(driver.step(facts(change)), {t: NOW, speed: 0, steer: 0.2});
    assert.deepEqual(driver.step(facts(change)), {t: NOW});
    // Nobody can take control now.
    assert.equal(new Driver(CONFIG).take(facts(change)), false);
    // Only the picture gives the control back by itself.
    assert.deepEqual(driver.step(facts()), comesBack ? DRIVES : {t: NOW});
    assert.equal(driver.holds, comesBack);
  });
}

test('the operator lets go: one stop, and then silence', () => {
  const driver = driving();
  driver.letGo();
  assert.deepEqual(driver.step(facts()), {t: NOW, speed: 0, steer: 0.2});
  assert.deepEqual(driver.step(facts()), {t: NOW});
});

test('the brake pedal wins', () => {
  const driver = driving();
  assert.equal(driver.step(facts({input: {steer: 0, throttle: 1, brake: 0.01}})).speed, 0);
  assert.equal(driver.step(facts({input: {steer: 0, throttle: 1, brake: 0}})).speed, 1.4);
});

// The delays of pictures that the car sent at these times, with the first stamp anywhere.
function delays(times, first = 0) {
  const delay = new Delay();
  return times.map(([sent, came]) => Math.round(delay.add(came, (first + sent * 90) % 2 ** 32)));
}

test('a picture is late when it needs longer than the fastest one', () => {
  // The slow start of a connection is no delay, and a steady 200 ms does not show.
  assert.deepEqual(delays([[0, 5300], [33, 5233], [66, 5266], [99, 5899]]), [0, 0, 0, 600]);
  // A link that is too slow: the pictures come all the time, and each one is older.
  const slow = delays(Array.from({length: 61}, (_, index) => [index * 33, index * 50]));
  assert.equal(slow[60], 1020);
  assert.ok(slow.every((value, index) => index === 0 || value > slow[index - 1]));
});

test('the stamp of a picture starts again at zero after 32 bits', () => {
  assert.deepEqual(delays([[0, 100], [33, 133], [66, 766]], 2 ** 32 - 1000), [0, 0, 600]);
});

test('two clocks that drift apart are no delay', () => {
  // 0.05 ms each second for an hour is 180 ms.
  const hour = Array.from({length: 3600}, (_, second) => [second * 1000, second * 1000.05]);
  assert.ok(Math.max(...delays(hour)) < 1);
});

test('the round trip leaves out the wait in the car', () => {
  assert.equal(roundTrip(1000, {t: 850, held: 60}), 90);
  assert.equal(roundTrip(1000, null), null);
  assert.equal(roundTrip(1000, {t: 999, held: 5}), 0);
});

test('the words follow the state', () => {
  const say = (changes, state) => words({
    why: null, busy: false, holds: true, setUp: true, wheel: true, ...changes,
    state: {mission: 'DRIVING', selected: 'teleop', bridge: 'DRIVING', fault: 'NONE', ...state}});
  assert.deepEqual(say({}).slice(0, 2), ['drive', 'Driving']);
  // Green only while the car really follows this page.
  assert.equal(say({holds: false})[0], 'ready');
  assert.equal(say({}, {bridge: undefined})[0], 'wait');
  for (const bridge of ['NO_COMMAND', 'RELEASE_PEDAL', 'WAITING', 'IDLE']) assert.equal(say({}, {bridge})[0], 'wait');
  assert.equal(say({}, {bridge: 'LATE_COMMAND'})[1], 'Link is too slow');
  assert.equal(say({}, {mission: 'READY', bridge: 'WAITING'})[1], 'Wait for the go');
  assert.equal(say({}, {bridge: 'RELEASE_PEDAL'})[1], 'Release the throttle');
  // The two topics do not change at the same moment.
  assert.deepEqual(say({}, {mission: 'FINISHED'}).slice(0, 2), ['wait', 'You have control']);
  assert.deepEqual(say({}, {mission: 'OFF'}), ['wait', 'Car is off', 'It gets ready when its checks pass.']);
  assert.equal(say({}, {mission: 'OFF', fault: 'CMD_STALE'})[2], 'Fault:\u00a0CMD_STALE. It gets ready when its checks pass.');
  assert.deepEqual(say({}, {selected: 'autocross'}).slice(0, 2), ['wait', 'Teleop is not selected']);
  assert.equal(say({holds: false}, {selected: 'autocross'})[0], 'ready');
  // The car reports its emergency also when the page has a problem of its own.
  assert.deepEqual(say({why: 'video'}, {mission: 'EMERGENCY', fault: 'CMD_STALE'}),
    ['stop', 'Emergency stop', 'Release the throttle. The crew must reset the car. Fault:\u00a0CMD_STALE.']);
  assert.equal(say({why: 'link'}, {mission: 'EMERGENCY'})[1], 'No link to the car');
  assert.equal(say({busy: true, why: 'link'})[1], 'Another page has control');
  // Red is only for a car that stops for this operator.
  for (const [why, title] of [['video', 'Picture stopped'], ['late', 'Picture is late'], ['slow', 'Link is too slow']]) {
    assert.deepEqual(say({why}).slice(0, 2), ['stop', title]);
    assert.equal(say({why, holds: false})[0], 'off');
  }
  assert.equal(say({why: 'hidden'})[1], 'Page is hidden');
  assert.equal(say({why: 'pedals'})[1], 'Check the pedals');
  assert.equal(say({why: 'wheel', wheel: false})[1], 'No wheel');
  assert.equal(say({why: 'wheel', setUp: false})[1], 'New wheel');
});

test('the button does only what works now', () => {
  const does = (changes, state) => action({
    why: null, holds: false, wheel: true, ...changes, state: {mission: 'READY', selected: 'teleop', ...state}});
  assert.equal(does({}), 'take');
  for (const why of ['link', 'hidden', 'pedals', 'video', 'late', 'slow']) assert.equal(does({why}), null);
  assert.equal(does({}, {selected: 'autocross'}), null);
  assert.equal(does({}, {mission: 'EMERGENCY'}), null);
  assert.equal(does({why: 'wheel'}), 'setup');
  assert.equal(does({why: 'wheel', wheel: false}), null);
  // The operator can always let go.
  for (const why of [null, 'video', 'late', 'slow']) assert.equal(does({why, holds: true}, {mission: 'EMERGENCY'}), 'release');
});
