import { EventEmitter } from "events";
import { promises as fs } from "fs";
import path from "path";

// The leader's shared live session. One JSON file holds it so a reload can
// resume. An in-process bus pushes each write to mirror tabs at once. Before,
// mirror tabs polled every 2 s. The viewer runs as one pm2 process
// (ecosystem.config.js), so one bus reaches every subscriber.

export type SessionCacheEvent = { type: "saved"; session: Record<string, unknown> } | { type: "cleared" };

const g = globalThis as { __tracksideSessionCacheBus?: EventEmitter };
const bus: EventEmitter = g.__tracksideSessionCacheBus || new EventEmitter();
bus.setMaxListeners(0);
g.__tracksideSessionCacheBus = bus;

export function sessionCachePath(): string {
  const dir = process.env.CACHE_DIR
    ? path.join(process.env.CACHE_DIR, "live_sessions")
    : path.join(process.cwd(), ".cache", "live_sessions");
  return path.join(dir, "latest.json");
}

export async function readSessionCache(): Promise<Record<string, unknown> | null> {
  try {
    return JSON.parse(await fs.readFile(sessionCachePath(), "utf-8"));
  } catch {
    return null;
  }
}

export async function writeSessionCache(payload: Record<string, unknown>): Promise<number> {
  const saved = { ...payload };
  const savedAt = Number(saved.savedAt) || Date.now();
  saved.savedAt = savedAt;
  const file = sessionCachePath();
  await fs.mkdir(path.dirname(file), { recursive: true });
  const tmp = `${file}.tmp`;
  await fs.writeFile(tmp, JSON.stringify(saved), "utf-8");
  await fs.rename(tmp, file);
  bus.emit("event", { type: "saved", session: saved } satisfies SessionCacheEvent);
  return savedAt;
}

export async function clearSessionCache(): Promise<void> {
  const file = sessionCachePath();
  await fs.rm(file, { force: true });
  await fs.rm(`${file}.tmp`, { force: true });
  bus.emit("event", { type: "cleared" } satisfies SessionCacheEvent);
}

export function subscribeSessionCache(listener: (event: SessionCacheEvent) => void): () => void {
  bus.on("event", listener);
  return () => { bus.off("event", listener); };
}

// SSE body for mirror tabs: the current session first, then every change.
export function sessionCacheStream(signal: AbortSignal, heartbeatMs = 15000): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  let cleanup = () => {};
  return new ReadableStream<Uint8Array>({
    async start(controller) {
      let closed = false;
      let pushed = false;
      const send = (event: SessionCacheEvent) => {
        if (closed) return;
        pushed = true;
        try { controller.enqueue(encoder.encode(`data: ${JSON.stringify(event)}\n\n`)); } catch { cleanup(); }
      };
      // Subscribe before the read, so a write during the read is not lost.
      const unsubscribe = subscribeSessionCache(send);
      const heartbeat = setInterval(() => {
        try { controller.enqueue(encoder.encode(": heartbeat\n\n")); } catch { cleanup(); }
      }, heartbeatMs);
      cleanup = () => {
        if (closed) return;
        closed = true;
        clearInterval(heartbeat);
        unsubscribe();
        signal.removeEventListener("abort", cleanup);
        try { controller.close(); } catch { /* already closed */ }
      };
      signal.addEventListener("abort", cleanup, { once: true });
      const current = await readSessionCache();
      // A save or clear pushed during the read is newer than what the read
      // returned. Do not send the older session after it.
      if (current && !pushed) send({ type: "saved", session: current });
    },
    cancel() { cleanup(); },
  });
}
