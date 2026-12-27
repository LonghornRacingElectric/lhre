import {test} from 'node:test';
import assert from 'node:assert/strict';
import {apply, learn, PARTS, PedalCheck, read, Sweep} from '../web/inputs.js';

// A wheel as Chrome shows it: axis 0 steers, axis 2 is the accelerator and axis 5 the brake.
// Both pedals are at 1 when released. Axis 9 is the hat switch, which rests outside -1 to 1.
const AXES = 10;
const REST = [0, 0, 1, 0, 0, 1, 0, 0, 0, 3.29, 0, 0];
const at = (changes, from = REST) => from.map((value, index) => changes[index] ?? value);

function sweep(part, setup, path) {
  const [first, ...later] = path;
  const seen = new Sweep({axes: first.slice(0, AXES), buttons: first.slice(AXES).map(value => ({value}))});
  later.forEach(values => seen.add(values));
  return seen.result(part, setup);
}
const there = (index, end, from) => [at({}, from), at({[index]: end}, from), at({}, from)];

function teach(paths) {
  return PARTS.reduce((setup, part) => {
    const found = sweep(part, setup, paths[part]);
    assert.equal(found.error, undefined, part);
    return learn(setup, part, found);
  }, {});
}
const WHEEL = {left: there(0, -0.5), right: there(0, 0.4), throttle: there(2, -1), brake: there(5, -1)};

test('the operator shows each control once', () => {
  assert.deepEqual(teach(WHEEL), {
    steer: {index: 0, rest: 0, end: -0.5, right: 0.4},
    throttle: {index: 2, rest: 1, end: -1},
    brake: {index: 5, rest: 1, end: -1},
  });
});

test('left is positive, and each side ends where the operator showed it', () => {
  const setup = teach(WHEEL);
  const steer = value => apply(setup, at({0: value})).steer;
  assert.equal(steer(-0.5), 1);
  assert.equal(steer(-0.25), 0.5);
  assert.equal(steer(0), 0);
  assert.equal(steer(0.2), -0.5);
  assert.equal(steer(0.4), -1);
  assert.deepEqual([steer(-1), steer(1)], [1, -1]);
});

test('a pedal is 0 near its rest and 1 near its end', () => {
  const setup = teach(WHEEL);
  const throttle = value => apply(setup, at({2: value})).throttle;
  assert.deepEqual([1, 0.91, 0, -0.91, -1].map(throttle), [0, 0, 0.5, 1, 1]);
  // Only the first and the last 5% do nothing.
  assert.ok(throttle(0.89) > 0 && throttle(-0.89) < 1);
});

test('the straight position is the one of the second step', () => {
  // Many wheels do not come back to the same value.
  const setup = teach({...WHEEL, right: there(0, 0.4, at({0: 0.04}))});
  assert.deepEqual(setup.steer, {index: 0, rest: 0.04, end: -0.5, right: 0.4});
});

test('a pedal need not come all the way back', () => {
  const back = value => sweep('brake', teach(WHEEL), [at({}), at({5: -1}), at({5: value})]);
  assert.deepEqual(back(0.8), {index: 5, rest: 0.8, end: -1});
  assert.deepEqual(back(0.5), {error: 'held'});
});

test('a pedal that is still down is refused, because its ends would change places', () => {
  assert.deepEqual(sweep('throttle', learn({}, 'left', {index: 0, rest: 0, end: -1}),
    [at({}), at({2: -1})]), {error: 'held'});
});

test('nothing that moves, and too little, is refused', () => {
  const setup = {steer: {index: 0, rest: 0, end: -1}};
  assert.deepEqual(sweep('left', {}, [REST, REST]), {error: 'still'});
  assert.deepEqual(sweep('left', {}, there(0, 0.09)), {error: 'still'});
  const both = {...setup, throttle: {index: 2, rest: 1, end: -1}};
  assert.deepEqual(sweep('brake', both, there(5, 0.71)), {error: 'still'});
  // A quarter turn of a wheel of 900 degrees is 0.2.
  assert.equal(sweep('left', {}, there(0, 0.11)).index, 0);
  assert.equal(sweep('brake', both, there(5, 0.69)).index, 5);
});

test('the control that moves most counts', () => {
  const setup = {steer: {index: 0, rest: 0, end: -1}};
  for (const [end, other, index] of [[0, -1, 5], [-1, 0, 2]]) {
    assert.equal(sweep('throttle', setup, [at({}), at({2: end, 5: other}), at({})]).index, index);
  }
});

test('right is on the same axis as left', () => {
  assert.equal(sweep('right', learn({}, 'left', sweep('left', {}, there(0, -0.5))), [at({}), at({0: 0.4, 1: 1}), at({})]).index, 0);
});

test('a button does not steer', () => {
  assert.deepEqual(sweep('left', {}, there(10, 1)), {error: 'still'});
});

test('the bar of a step shows how far the control is, from 0 to 1', () => {
  const seen = new Sweep({axes: at({}).slice(0, AXES), buttons: []});
  const travel = changes => { seen.add(at(changes).slice(0, AXES)); return seen.travel; };
  assert.equal(travel({}), 0);
  // The hat switch moves by more than a control can.
  assert.equal(travel({0: -0.5, 9: -1}), 0.5);
  assert.equal(travel({5: -1}), 1);
});

test('the same side twice is refused', () => {
  const setup = learn({}, 'left', sweep('left', {}, there(0, -0.5)));
  assert.deepEqual(sweep('right', setup, there(0, -0.5)), {error: 'side'});
});

test('a key, the hat switch and the wheel do not hide the control', () => {
  const path = [at({}), at({0: -0.5, 9: -1, 10: 1}), at({})];
  assert.equal(sweep('left', {}, path).index, 0);
  // The wheel turns more than the pedal moves.
  const setup = teach(WHEEL);
  assert.equal(sweep('throttle', {steer: setup.steer}, [at({}), at({0: -1, 2: 0, 11: 1}), at({})]).index, 2);
});

test('one axis can be both pedals', () => {
  const rest = at({2: 0});
  const setup = teach({...WHEEL, throttle: there(2, -1, rest), brake: there(2, 1, rest)});
  assert.deepEqual(apply(setup, at({2: -1})), {steer: 0, throttle: 1, brake: 0});
  assert.deepEqual(apply(setup, at({2: 1})), {steer: 0, throttle: 0, brake: 1});
  assert.deepEqual(sweep('brake', setup, there(2, -1, rest)), {error: 'still'});
});

test('the triggers of a controller are buttons', () => {
  const setup = teach({...WHEEL, throttle: there(10, 1), brake: there(11, 1)});
  assert.equal(apply(setup, at({10: 0.5})).throttle, 0.5);
  assert.deepEqual(read({axes: [0.1], buttons: [{value: 0.7, pressed: true}]}), [0.1, 0.7]);
});

test('a gamepad without these controls gives nothing', () => {
  assert.equal(apply(teach(WHEEL), [0, 0]), null);
  assert.equal(apply(teach(WHEEL), at({2: NaN})), null);
});

test('the pedal check needs both pedals, down and up again', () => {
  const setup = teach(WHEEL), check = new PedalCheck();
  const add = changes => { check.add(apply(setup, at(changes))); return check.done; };
  // The browser gives 0 for each axis that did not move yet: half of the pedal.
  assert.equal(add({2: 0, 5: 0}), false);
  assert.equal(add({}), false);
  assert.equal(add({2: -1}), false);
  assert.equal(add({5: -1}), false);
  assert.equal(add({}), true);
});

test('the pedal check never passes a pedal with the wrong ends that nobody presses', () => {
  const setup = {...teach(WHEEL), throttle: {index: 2, rest: -1, end: 1}}, check = new PedalCheck();
  for (const changes of [{}, {5: -1}, {}]) check.add(apply(setup, at(changes)));
  assert.equal(check.done, false);
});
