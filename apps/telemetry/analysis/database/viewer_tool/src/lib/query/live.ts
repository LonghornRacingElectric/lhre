import { latestSnapshot } from "./latest";
import { NextRequest, NextResponse } from "next/server";
import { buildNormalizedSensorRoutes } from "../kafka/kafkaConsumer";
import { normalizeLivePayload } from "../motec/live";
import { gatewayRequest } from "./gateway";
import type { GatewayLiveStatus, GatewayRow } from "./client";

const logicalTopics = new Set(["sensor_data", "car_visualization", "driver_input_visualizer", "map", "live_banner", "dashboard_screen", "timing_deltas", "shutdown_screen", "thermal_headroom", "energy_budget"]);
const sourceFor = (topic: string) => logicalTopics.has(topic) ? "sensor_data" : topic;

// A latest value older than this is a stored readout, not a live sample.
// The "latest" events still show it, with its age.
export const LIVE_SAMPLE_WINDOW_MS = 2000;

function liveCutoffNs(evaluatedAtMs: unknown, rows: GatewayRow[]) {
  let reference = BigInt(0);
  if (typeof evaluatedAtMs === "number" && Number.isFinite(evaluatedAtMs)) {
    reference = BigInt(Math.trunc(evaluatedAtMs)) * BigInt(1_000_000);
  } else {
    for (const row of rows) {
      const ns = BigInt(row.sample_time_ns);
      if (ns > reference) reference = ns;
    }
  }
  const window = BigInt(LIVE_SAMPLE_WINDOW_MS) * BigInt(1_000_000);
  return reference > window ? reference - window : BigInt(0);
}

// Preserve existing viewer SSE shapes while the gateway owns Kafka access.
export async function gatewayLive(req: NextRequest, mode: "kafka" | "motec" | "status") {
  const requested = (req.nextUrl.searchParams.get("topics") || req.nextUrl.searchParams.get("topic") || (mode === "status" ? "car_status" : "sensor_data")).split(",").filter(Boolean);
  const sources = [...new Set(requested.map(sourceFor))];
  const encoder = new TextEncoder();
  const seen = new Map<string, bigint>();
  const abort = new AbortController();
  let heartbeat: ReturnType<typeof setInterval> | undefined;
  const stop = () => { clearInterval(heartbeat); abort.abort(); };
  req.signal.addEventListener("abort", stop, { once: true });
  const activeReaders: ReadableStreamDefaultReader<Uint8Array>[] = [];
  let upstreams;
  try {
    upstreams = await Promise.all(sources.map(async topic => {
      // One row per signal each tick. A raw 2 s window was about 8.5 MB per
      // tick for each client, and every consumer below keeps only the newest
      // value per signal.
      const query = { car: "artemis", signals: ["*"], agg: "latest", t0: "", t1: "live" };
      const path = topic === "sensor_data" ? `/v1/stream?query=${encodeURIComponent(JSON.stringify(query))}` : `/v1/topics/${encodeURIComponent(topic)}`;
      return { topic, response: await gatewayRequest(new NextRequest(req.url, { headers: req.headers, signal: abort.signal }), path) };
    }));
  } catch (error) {
    stop();
    req.signal.removeEventListener("abort", stop);
    throw error;
  }
  const failure = upstreams.find(s => !s.response.ok);
  if (failure) { stop(); req.signal.removeEventListener("abort", stop); return failure.response; }
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      const send = (event: unknown) => controller.enqueue(encoder.encode(`data: ${JSON.stringify(event)}\n\n`));
      heartbeat = setInterval(() => {
        try { controller.enqueue(encoder.encode(": heartbeat\n\n")); } catch { stop(); }
      }, 15000);
      const tasks = upstreams.map(async ({ topic, response }) => {
        const reader = response.body!.getReader(); activeReaders.push(reader);
        const decoder = new TextDecoder(); let buffer = "";
        let previousFreshness = "";
        try {
          while (!abort.signal.aborted) {
            const { value, done } = await reader.read();
            if (done) throw new Error(`${topic} stream ended`);
            buffer += decoder.decode(value, { stream: true });
            let boundary: number;
            while ((boundary = buffer.indexOf("\n\n")) >= 0) {
              const chunk = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 2);
              for (const line of chunk.split("\n")) {
                if (!line.startsWith("data: ")) continue;
                const event = JSON.parse(line.slice(6));
                if (event.type === "gap") { send(mode === "motec" ? { type: "status", topic, ok: false, recoverable: true, message: event.message } : { kind: "status", ok: false, message: event.message }); continue; }
                if (topic === "sensor_data" && mode === "motec") {
                  const snapshot = latestSnapshot(event.page?.data || []);
                  const sample = normalizeLivePayload(snapshot.payload, "artemis");
                  if (sample) send({ type: "latest", topic: "sensor_latest", sample, field_times_ms: snapshot.times,
                    evaluated_at_ms: event.page.evaluated_at_ms, coverage: event.page.coverage, live: event.page.live });
                }
                let payload: Record<string, unknown>;
                let timestamp: string;
                if (topic === "sensor_data") {
                  const live = event.page?.live as GatewayLiveStatus | undefined;
                  if (live && JSON.stringify(live) !== previousFreshness) {
                    previousFreshness = JSON.stringify(live);
                    const message = !live.ready ? "Live consumer reconnecting" : live.kafka_lag_messages === null ? "Live consumer lag unknown" : live.kafka_lag_messages > 0 ? `Live consumer catching up (${live.kafka_lag_messages} messages)` : "Live consumer caught up";
                    send({ ...(mode === "motec" ? { type: "status", topic } : { kind: "status" }), ok: true, message, live });
                  }
                  let changed = false;
                  const latest: Record<string, unknown> = { car_type: "artemis" };
                  const rows = (event.page?.data || []) as GatewayRow[];
                  const cutoff = liveCutoffNs(event.page?.evaluated_at_ms, rows);
                  for (const row of rows) {
                    const ns = BigInt(row.sample_time_ns);
                    if (ns < cutoff || ns <= (seen.get(row.signal) ?? BigInt(0))) continue;
                    seen.set(row.signal, ns); changed = true;
                    const [group, field] = row.signal.split(".");
                    ((latest[group] ||= {}) as Record<string, unknown>)[field] = row.value;
                    latest.time = Math.max(Number(latest.time || 0), Date.parse(row.ts));
                  }
                  if (!changed) continue;
                  payload = latest; timestamp = String(latest.time);
                } else {
                  payload = JSON.parse(event.payload); timestamp = event.timestamp;
                }
                if (mode === "status") { send(payload); continue; }
                if (mode === "motec") {
                  const sample = normalizeLivePayload(payload, "artemis");
                  if (sample) send({ type: "sample", topic, transport: topic === "sensor_data" ? "protobuf" : "json", sample, live: event.page?.live });
                  continue;
                }
                const normalized = topic === "sensor_data" || topic === "grafana_data_artemis" ? buildNormalizedSensorRoutes(payload, "artemis") : {};
                for (const target of requested.filter(t => sourceFor(t) === topic)) {
                  send({ topic: target, partition: event.partition ?? 0, offset: event.offset ?? timestamp, timestamp, headers: { car_type: "artemis" }, payload: JSON.stringify(normalized[target] ?? payload), live: event.page?.live });
                }
              }
            }
          }
        } finally { reader.releaseLock(); }
      });
      Promise.all(tasks).catch(() => {
        if (!abort.signal.aborted) {
          try { send({ ...(mode === "motec" ? { type: "status", topic: "sensor_data" } : { kind: "status" }), ok: false, message: "Gateway live feed disconnected" }); } catch {}
        }
      }).finally(() => {
        stop();
        req.signal.removeEventListener("abort", stop);
        for (const reader of activeReaders) void reader.cancel().catch(() => {});
        try { controller.close(); } catch {}
      });
    },
    cancel() { stop(); for (const reader of activeReaders) void reader.cancel().catch(() => {}); },
  });
  return new NextResponse(stream, { headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-store", "X-Accel-Buffering": "no" } });
}
