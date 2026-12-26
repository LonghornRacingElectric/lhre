// The scripts behind the Mission and Safety indicators of lhr_master.json: a status that
// stops must become OLD while other messages still arrive.
//
// Run with Node 22.13 or later: node --test foxglove/state_scripts.test.mjs

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';
import test from 'node:test';

const layout = JSON.parse(readFileSync(new URL('lhr_master.json', import.meta.url), 'utf8'));
const MISSION = '/lhr/mission/status';
const SAFETY = '/lhr/safety/status';
const ODOM = '/lhr/vehicle/odom';
let copies = 0;

// Load a new copy of a script, as Foxglove does. It gives back a function that takes a
// topic, the receive time in seconds and the message, and returns the state.
async function load(id) {
  const code = stripTypeScriptTypes(layout.userNodes[id].sourceCode.replace(/^import .*$/m, ''));
  copies += 1;
  const script = await import(`data:text/javascript,${encodeURIComponent(code)}//${copies}`);
  return (topic, seconds, message = {}) => {
    assert(script.inputs.includes(topic));
    const receiveTime = { sec: Math.floor(seconds), nsec: Math.round((seconds % 1) * 1e9) };
    return script.default({ topic, receiveTime, message }).state;
  };
}

const cases = [
  { id: 'lhr-mission-state', topic: MISSION, good: { data: 'DRIVING' }, shows: 'DRIVING', other: ODOM },
  { id: 'lhr-safety-state', topic: SAFETY, good: { level: 0 }, shows: 'OK', other: ODOM },
  { id: 'lhr-safety-state', topic: SAFETY, good: { level: 0 }, shows: 'OK', other: MISSION },
];
for (const { id, topic, good, shows, other } of cases) {
  test(`${topic} becomes OLD while ${other} goes on`, async () => {
    const receive = await load(id);
    assert.equal(receive(other, 9), '', 'no rule has this value, so the panel shows its fallback');
    assert.equal(receive(topic, 10, good), shows);
    assert.equal(receive(other, 11), shows, 'an age of 1 s is not old yet');
    assert.equal(receive(other, 11.01), 'OLD');
    assert.equal(receive(other, 60), 'OLD');
    assert.equal(receive(topic, 60.1, good), shows, 'a new status ends it');
  });

  test(`${topic} is right after a seek with ${other}`, async () => {
    const receive = await load(id);
    receive(topic, 10, good);
    receive(topic, 100, good);
    receive(other, 200);
    // Foxglove sends the last message of each topic before the new time, oldest first.
    assert.equal(receive(topic, 50, good), shows, 'times after the seek do not count');
    assert.equal(receive(other, 50.5), shows);
    receive(topic, 10, good);
    assert.equal(receive(other, 50.5), 'OLD', 'the status stopped long before the new time');
  });
}

test('the safety state follows the level', async () => {
  const receive = await load('lhr-safety-state');
  assert.deepEqual([0, 1, 2, 0].map((level, i) => receive(SAFETY, i / 20, { level })),
    ['OK', 'TRIP', 'TRIP', 'OK']);
});
