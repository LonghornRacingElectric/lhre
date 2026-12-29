import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm, access } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { spawnSync } from 'node:child_process';
import ffmpeg from 'ffmpeg-static';
import { allowedOrigin, compressionArgs, createVideoHelper, parseSyncOutput, syncArgs } from './video-helper.mjs';

test('origin restrictions and fixed conversion arguments', () => {
  assert.equal(allowedOrigin('http://localhost:3002'), true);
  assert.equal(allowedOrigin('https://evil.example'), false);
  assert.equal(allowedOrigin('http://localhost.evil.example'), false);
  assert.equal(allowedOrigin('null'), false);
  assert.equal(allowedOrigin('https://lapdog.example', ['https://lapdog.example']), true);
  const args = compressionArgs('input.bin', 'output.mp4');
  assert.equal(args.includes('libx264'), true);
  assert.equal(args[args.indexOf('-fpsmax') + 1], '60');
  assert.equal(args.includes('-t'), false);
});

test('real conversion, failure, auth and cancellation', { timeout: 30000 }, async () => {
  const root = await mkdtemp(join(tmpdir(), 'lapdog-helper-test-'));
  const source = join(root, 'sample.mp4');
  const generated = spawnSync(ffmpeg, ['-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=24', '-f', 'lavfi', '-i', 'sine=frequency=440', '-t', '2', '-c:v', 'libx264', '-c:a', 'aac', source], { windowsHide: true });
  assert.equal(generated.status, 0, generated.stderr?.toString());
  const helper = createVideoHelper();
  await new Promise(resolve => helper.server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${helper.server.address().port}`;
  const origin = { Origin: 'http://localhost:3002' };
  try {
    assert.equal((await fetch(base + '/health', { headers: { Origin: 'https://evil.example' } })).status, 403);
    assert.equal((await fetch(base + '/jobs', { method: 'POST', headers: origin })).status, 401);
    const health = await (await fetch(base + '/health', { headers: origin })).json();
    const headers = { ...origin, Authorization: 'Bearer ' + health.token };
    const job = await (await fetch(base + '/jobs', { method: 'POST', headers })).json();
    assert.equal((await fetch(base + '/jobs', { method: 'POST', headers })).status, 409);
    const input = await readFile(source);
    assert.equal((await fetch(base + '/jobs/' + job.id + '/source', { method: 'PUT', headers, body: input })).status, 202);
    let state;
    for (let i = 0; i < 100; i++) {
      state = await (await fetch(base + '/jobs/' + job.id, { headers })).json();
      if (['ready', 'error'].includes(state.state)) break;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    assert.equal(state.state, 'ready', state.error);
    assert.ok(Math.abs(state.duration - 2) < 0.1);
    const output = Buffer.from(await (await fetch(base + '/jobs/' + job.id + '/output', { headers })).arrayBuffer());
    assert.equal(output.subarray(4, 8).toString(), 'ftyp');
    assert.equal((await fetch(base + '/jobs/' + job.id, { method: 'DELETE', headers })).status, 200);
    assert.equal((await fetch(base + '/jobs/' + job.id, { headers })).status, 404);
    assert.deepEqual(await readFile(source), input);
    const bad = await (await fetch(base + '/jobs', { method: 'POST', headers })).json();
    await fetch(base + '/jobs/' + bad.id + '/source', { method: 'PUT', headers, body: Buffer.from('not a video') });
    for (let i = 0; i < 100; i++) {
      state = await (await fetch(base + '/jobs/' + bad.id, { headers })).json();
      if (state.state === 'error') break;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    assert.equal(state.state, 'error');
    await fetch(base + '/jobs/' + bad.id, { method: 'DELETE', headers });
    const cancel = await (await fetch(base + '/jobs', { method: 'POST', headers })).json();
    const submitted = await (await fetch(base + '/jobs/' + cancel.id + '/source', { method: 'PUT', headers, body: input })).json();
    assert.equal(submitted.state, 'encoding');
    assert.equal((await fetch(base + '/jobs/' + cancel.id, { method: 'DELETE', headers })).status, 200);
    assert.equal((await fetch(base + '/jobs/' + cancel.id, { headers })).status, 404);
    await access(source);
  } finally { await helper.close(); await rm(root, { recursive: true, force: true }); }
});

test('a job its page stopped polling does not block the next one', async () => {
  const helper = createVideoHelper();
  await new Promise(resolve => helper.server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${helper.server.address().port}`;
  const origin = { Origin: 'http://localhost:3002' };
  const now = Date.now;
  try {
    const health = await (await fetch(base + '/health', { headers: origin })).json();
    const headers = { ...origin, Authorization: 'Bearer ' + health.token };
    const lost = await (await fetch(base + '/jobs', { method: 'POST', headers })).json();
    assert.equal((await fetch(base + '/jobs', { method: 'POST', headers })).status, 409);
    Date.now = () => now() + 3 * 60 * 1000; // the page reloaded 3 minutes ago and never polled again
    assert.equal((await fetch(base + '/jobs', { method: 'POST', headers })).status, 201);
    assert.equal((await fetch(base + '/jobs/' + lost.id, { headers })).status, 404);
  } finally { Date.now = now; await helper.close(); }
});

test('the sync runs the overlay_video tool with isolated Python', () => {
  const args = syncArgs('/tmp/clip.bin', '/tmp/telemetry.json', '/repo/apps/telemetry/analysis');
  assert.equal(args[0], '-I');
  assert.deepEqual(args.slice(3), ['/repo/apps/telemetry/analysis', 'overlay_video.sync_clip', '/tmp/clip.bin', '/tmp/telemetry.json']);
});

test('the sync output is one JSON line, and anything else is a failure of the tool', () => {
  const ok = { ok: true, clip_t0_logger_s: 12.5, checks: {} };
  assert.deepEqual(parseSyncOutput(JSON.stringify(ok) + '\n', '', 0), { state: 'done', result: ok });
  assert.equal(parseSyncOutput('{"ok": false, "error": "x", "checks": {}}', '', 1).state, 'done');
  const crashed = parseSyncOutput('', 'Traceback\nModuleNotFoundError: No module named numpy', 1);
  assert.equal(crashed.state, 'error');
  assert.match(crashed.error, /numpy/);
  assert.equal(parseSyncOutput('not json', '', 0).state, 'error');
  assert.equal(parseSyncOutput('{"x": 1}', '', 0).state, 'error');
});

const python = spawnSync(process.platform === 'win32' ? 'python' : 'python3', ['-c', 'import numpy'], { windowsHide: true });
test('the clip sync reads the telemetry beside the encode and keeps the source until both finish', { skip: python.status !== 0 && 'Python with NumPy is not available', timeout: 60000 }, async () => {
  const root = await mkdtemp(join(tmpdir(), 'lapdog-helper-sync-'));
  const source = join(root, 'plain.mp4');
  const generated = spawnSync(process.env.LAPDOG_FFMPEG_PATH || ffmpeg, ['-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10', '-t', '1', '-c:v', 'libx264', source], { windowsHide: true });
  assert.equal(generated.status, 0, generated.stderr?.toString());
  const helper = createVideoHelper();
  await new Promise(resolve => helper.server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${helper.server.address().port}`;
  const origin = { Origin: 'http://localhost:3002' };
  try {
    const health = await (await fetch(base + '/health', { headers: origin })).json();
    assert.equal(health.sync, true);
    const headers = { ...origin, Authorization: 'Bearer ' + health.token };
    const job = await (await fetch(base + '/jobs', { method: 'POST', headers })).json();
    const telemetry = JSON.stringify({ t_s: [1, 2, 3], lat: [30, 30, 30], lon: [-97, -97, -97], speed_mps: [1, 1, 1] });
    assert.equal((await fetch(base + '/jobs/' + job.id + '/telemetry', { method: 'PUT', headers, body: 'not json' })).status, 400);
    assert.equal((await fetch(base + '/jobs/' + job.id + '/telemetry', { method: 'PUT', headers, body: telemetry })).status, 200);
    assert.equal((await fetch(base + '/jobs/' + job.id + '/telemetry', { method: 'PUT', headers, body: telemetry })).status, 409);
    assert.equal((await fetch(base + '/jobs/' + job.id + '/source', { method: 'PUT', headers, body: await readFile(source) })).status, 202);
    let state;
    for (let i = 0; i < 400; i++) {
      state = await (await fetch(base + '/jobs/' + job.id, { headers })).json();
      if (state.state === 'ready' && state.sync && state.sync.state !== 'running') break;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    assert.equal(state.state, 'ready', state.error);
    // The clip has no GoPro track, and the telemetry is too short. Both are reported, not thrown.
    assert.equal(state.sync.state, 'done', state.sync.error);
    assert.equal(state.sync.result.ok, false);
    assert.ok(state.sync.result.error);
    const late = await fetch(base + '/jobs/' + job.id + '/telemetry', { method: 'PUT', headers, body: telemetry });
    assert.equal(late.status, 409);
    const plain = await (await fetch(base + '/jobs', { method: 'POST', headers })).json();
    assert.equal((await fetch(base + '/jobs/' + plain.id + '/source', { method: 'PUT', headers, body: await readFile(source) })).status, 202);
    state = await (await fetch(base + '/jobs/' + plain.id, { headers })).json();
    assert.equal(state.sync, null);
  } finally { await helper.close(); await rm(root, { recursive: true, force: true }); }
});
