// Browser-side parser for /api/motec/live/session-cache/stream events. It is
// apart from sessionCache.ts, which imports Node's fs.
export type SessionCacheMessage<T> = { type: "saved"; session: T } | { type: "cleared" };

export function parseSessionCacheEvent<T>(data: string): SessionCacheMessage<T> | null {
  try {
    const event = JSON.parse(data);
    if (event?.type === "saved" && event.session && typeof event.session === "object") return event;
    if (event?.type === "cleared") return event;
  } catch {
    // A malformed event is ignored. The next save replaces it.
  }
  return null;
}
