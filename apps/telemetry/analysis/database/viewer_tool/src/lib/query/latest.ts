import type { GatewayRow } from "./client";

export const STALE_AFTER_MS = 3500;

export function latestSnapshot(rows: GatewayRow[]) {
  const payload: Record<string, unknown> = { car_type: "artemis", time: 0 };
  const times: Record<string, number> = {};
  const nanos = new Map<string, bigint>();
  for (const row of rows) {
    const [group, field] = row.signal.split(".");
    const ns = BigInt(row.sample_time_ns);
    const stamp = Number(ns / BigInt(1_000_000));
    if ((nanos.get(row.signal) ?? BigInt(0)) > ns) continue;
    nanos.set(row.signal, ns);
    times[row.signal] = stamp;
    ((payload[group] ||= {}) as Record<string, unknown>)[field] = row.value;
    payload.time = Math.max(Number(payload.time), stamp);
  }
  return { payload, times };
}

export function readingAges(times: Record<string, number>, evaluatedAt: number) {
  return Object.entries(times).map(([signal, stamp]) => {
    const ageMs = evaluatedAt - stamp;
    return { signal, stamp, ageMs, stale: ageMs < 0 || ageMs >= STALE_AFTER_MS };
  });
}
