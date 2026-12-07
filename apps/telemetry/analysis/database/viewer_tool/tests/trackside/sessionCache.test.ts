import { afterEach, beforeEach, expect, it } from "vitest";
import { mkdtempSync, rmSync } from "fs";
import { tmpdir } from "os";
import path from "path";
import { clearSessionCache, readSessionCache, sessionCacheStream, writeSessionCache } from "../../src/lib/trackside/sessionCache";
import { parseSessionCacheEvent } from "../../src/lib/trackside/sessionCacheEvents";

let dir = "";
const previous = process.env.CACHE_DIR;
beforeEach(() => { dir = mkdtempSync(path.join(tmpdir(), "session-cache-")); process.env.CACHE_DIR = dir; });
afterEach(() => { process.env.CACHE_DIR = previous; rmSync(dir, { recursive: true, force: true }); });

async function nextEvent(reader: ReadableStreamDefaultReader<Uint8Array>) {
  const decoder = new TextDecoder();
  let text = "";
  while (!text.includes("\n\n")) {
    const { value, done } = await reader.read();
    if (done) throw new Error("stream ended");
    text += decoder.decode(value, { stream: true });
  }
  return parseSessionCacheEvent<Record<string, unknown>>(text.trim().slice("data: ".length));
}

it("pushes the saved session, then each save and clear, to a mirror stream", async () => {
  await writeSessionCache({ laps: 1, savedAt: 10 });
  const abort = new AbortController();
  const reader = sessionCacheStream(abort.signal).getReader();
  expect(await nextEvent(reader)).toEqual({ type: "saved", session: { laps: 1, savedAt: 10 } });
  await writeSessionCache({ laps: 2, savedAt: 20 });
  expect(await nextEvent(reader)).toEqual({ type: "saved", session: { laps: 2, savedAt: 20 } });
  await clearSessionCache();
  expect(await nextEvent(reader)).toEqual({ type: "cleared" });
  expect(await readSessionCache()).toBeNull();
  abort.abort();
  expect((await reader.read()).done).toBe(true);
});

it("sends nothing on connect when no session is saved", async () => {
  const abort = new AbortController();
  const reader = sessionCacheStream(abort.signal).getReader();
  await writeSessionCache({ laps: 3, savedAt: 30 });
  expect(await nextEvent(reader)).toEqual({ type: "saved", session: { laps: 3, savedAt: 30 } });
  abort.abort();
});

it("stops pushing to a stream after its client goes away", async () => {
  const abort = new AbortController();
  const reader = sessionCacheStream(abort.signal).getReader();
  abort.abort();
  expect((await reader.read()).done).toBe(true);
  // A write after the abort must not throw on the closed controller.
  await expect(writeSessionCache({ laps: 4, savedAt: 40 })).resolves.toBe(40);
});

it("ignores malformed session cache events", () => {
  expect(parseSessionCacheEvent("not json")).toBeNull();
  expect(parseSessionCacheEvent(JSON.stringify({ type: "saved" }))).toBeNull();
  expect(parseSessionCacheEvent(JSON.stringify({ type: "other" }))).toBeNull();
});
