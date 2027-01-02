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

async function writeJson(file: string, value: unknown): Promise<void> {
  await fs.mkdir(path.dirname(file), { recursive: true });
  const tmp = `${file}.tmp`;
  await fs.writeFile(tmp, JSON.stringify(value), "utf-8");
  await fs.rename(tmp, file);
}

export async function writeSessionCache(payload: Record<string, unknown>): Promise<number> {
  const saved = { ...payload };
  const savedAt = Number(saved.savedAt) || Date.now();
  saved.savedAt = savedAt;
  await writeJson(sessionCachePath(), saved);
  bus.emit("event", { type: "saved", session: saved } satisfies SessionCacheEvent);
  return savedAt;
}

export async function clearSessionCache(): Promise<void> {
  const file = sessionCachePath();
  await fs.rm(file, { force: true });
  await fs.rm(`${file}.tmp`, { force: true });
  bus.emit("event", { type: "cleared" } satisfies SessionCacheEvent);
}

/**
 * The person who started the live session. Only the presence route writes it. It is not in the
 * session cache, because every person with driveday.edit can write that. The file keeps it when the
 * viewer restarts.
 */
export interface SessionStarter { session: string; login: string }

const starterPath = () => path.join(path.dirname(sessionCachePath()), "starter.json");

export async function readStarter(): Promise<SessionStarter | null> {
  try {
    return JSON.parse(await fs.readFile(starterPath(), "utf-8"));
  } catch {
    return null;
  }
}

export const writeStarter = (starter: SessionStarter): Promise<void> => writeJson(starterPath(), starter);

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
