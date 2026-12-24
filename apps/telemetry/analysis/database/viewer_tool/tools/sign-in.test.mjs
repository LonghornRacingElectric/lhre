/* Starts the built viewer (`npm run build` first) and checks who gets in. The unit tests in tests/access call
   the middleware directly. Only this test shows that Next runs it, and that signed-in requests still work. */
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { after, test } from 'node:test';

const next = createRequire(import.meta.url).resolve('next/dist/bin/next');
// The headers that the sign-in proxy adds for a signed-in person.
const signedIn = { authorization: `Basic ${btoa('driver:proxy-secret')}`, 'x-telemetry-role': 'Viewer', 'content-type': 'application/json' };
const started = [];
after(() => started.forEach(child => child.kill()));

/** Start the build on a free port and return its address. An empty setting wins over the one in a root .env. */
async function startViewer(settings) {
  const child = spawn(process.execPath, [next, 'start', '--port', '0', '--hostname', '127.0.0.1'], { env: { ...process.env, ...settings } });
  started.push(child);
  return new Promise((resolve, reject) => {
    let log = '';
    const read = chunk => {
      log += chunk;
      const url = log.match(/Local:\s+(http:\S+)/)?.[1];
      if (url && log.includes('Ready in')) resolve(url);
    };
    child.stdout.on('data', read); child.stderr.on('data', read);
    child.on('exit', code => reject(new Error(`next start stopped (${code}): ${log}`)));
  });
}

test('a viewer behind the sign-in proxy', async t => {
  // Port 1 refuses at once, so no Postgres from a .env file can answer.
  const url = await startViewer({ SIGN_IN_PROXY_SECRET: 'proxy-secret', TELEMETRY_DATABASE_URL: 'postgresql://viewer@127.0.0.1:1/telemetry' });

  await t.test('refuses a request from outside the proxy', async () => {
    for (const path of ['/', '/trackside-live', '/telem_logo.png', '/api/me', '/api/dash/messages']) {
      assert.equal((await fetch(url + path)).status, 401, path);
    }
  });

  await t.test('serves a signed-in person, logo included', async () => {
    // With no Postgres, the default matrix applies. A person outside the telemetry team can only edit drive-day data.
    const me = await (await fetch(`${url}/api/me`, { headers: signedIn })).json();
    assert.deepEqual([me.name, me.teams, me.permissions], ['driver', [], ['driveday.edit']]);
    assert.match(me.accessError, /default matrix applies/);
    assert.equal((await fetch(`${url}/api/dash/raceplan`, { method: 'PUT', headers: signedIn, body: '{}' })).status, 403);
    const html = await (await fetch(`${url}/trackside-live`, { headers: signedIn })).text();
    assert.doesNotMatch(html, /_next\/image/);
    assert.equal((await fetch(`${url}/telem_logo.png`, { headers: signedIn })).status, 200);
  });

  await t.test('passes a large live session to its route whole', async () => {
    for (const megabytes of [1, 9, 25]) {
      const body = JSON.stringify({ clientId: 'a', name: 'driver', pad: 'x'.repeat(megabytes * 1024 * 1024) });
      const response = await fetch(`${url}/api/motec/live/presence`, { method: 'POST', headers: signedIn, body });
      assert.equal(response.status, 200, `${megabytes} MB: ${await response.text()}`);
    }
  });
});

test('a deployed viewer with no secret refuses everyone', async () => {
  const url = await startViewer({ SIGN_IN_PROXY_SECRET: '', NODE_ENV: 'development' });
  for (const path of ['/', '/api/me']) assert.equal((await fetch(url + path, { headers: signedIn })).status, 401, path);
});
