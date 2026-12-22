import { expect, it, vi } from "vitest";
import { NextRequest } from "next/server";
import { gatewayLive, LIVE_SAMPLE_WINDOW_MS } from "../../src/lib/query/live";
import { gatewayRequest } from "../../src/lib/query/gateway";
import { readingAges } from "../../src/lib/query/latest";

// Replace the network boundary; routing and widget normalization remain real.
vi.mock("../../src/lib/query/gateway", () => ({ gatewayRequest: vi.fn() }));

const start = Date.UTC(2026, 10, 12, 12);
const row = (signal: string, stamp: number, value: unknown) => ({
  signal, ts: new Date(stamp).toISOString(), sample_time_ns: String(BigInt(stamp) * BigInt(1_000_000)),
  session_start_ms: String(start - 60000), value,
});
const feed = (events: unknown[]) => new Response(events.map(event => `data: ${JSON.stringify(event)}\n\n`).join(""));
const messages = async (response: Response) => (await response.text()).trim().split("\n\n").map(line => JSON.parse(line.slice(6)));

it("updates connection freshness without replaying unchanged samples", async () => {
  const rows = [row("controls.apps1_travel", start, 0)];
  const live = { ready: true, kafka_lag_messages: 5, latest_sample_ms: start, observed_at_ms: start + 1000 };
  vi.mocked(gatewayRequest).mockResolvedValue(feed([
    { type: "data", page: { data: rows, live } },
    { type: "data", page: { data: rows, live: { ...live, kafka_lag_messages: 0 } } },
    { type: "gap", message: "Kafka coverage is incomplete" },
  ]));
  const received = await messages(await gatewayLive(new NextRequest("http://localhost/api/kafka/stream?topics=sensor_data"), "kafka"));
  const samples = received.filter(event => event.topic === "sensor_data");
  expect(samples).toHaveLength(1);
  expect(JSON.parse(samples[0].payload).controls.apps1_travel).toBe(0);
  const statuses = received.filter(event => event.kind === "status");
  expect(statuses.some(event => event.ok && event.live?.kafka_lag_messages === 0)).toBe(true);
  expect(statuses.some(event => !event.ok && event.message === "Kafka coverage is incomplete")).toBe(true);
});

it("ends the viewer subscription when an upstream disconnects", async () => {
  const cancelled = vi.fn();
  vi.mocked(gatewayRequest).mockImplementation(async (_req, path) => {
    return new Response(new ReadableStream({
      start(controller) { if (path.startsWith("/v1/stream")) controller.close(); },
      cancel: cancelled,
    }));
  });
  const events = await messages(await gatewayLive(new NextRequest("http://localhost/api/motec/live/stream?topic=sensor_data,car_status"), "motec"));
  expect(events.at(-1)).toMatchObject({ type: "status", ok: false });
  expect(cancelled).toHaveBeenCalled();
});

it("restores old readouts, preserves their age and resumes native observations after a gap", async () => {
  const apps = row("controls.apps1_travel", start, 0);
  const oldPack = row("pack.hv_pack_v", start - 30000, 420);
  const newPack = row("pack.hv_pack_v", start + 10000, 430);
  vi.mocked(gatewayRequest).mockResolvedValue(feed([
    { type: "data", page: { data: [apps, oldPack], evaluated_at_ms: start, coverage: "persisted_only" } },
    { type: "gap", message: "reconnecting" },
    { type: "data", page: { data: [apps, newPack, row("pack.hv_c", start + 10000, 50)], evaluated_at_ms: start + 10000, coverage: "merged" } },
  ]));
  const events = await messages(await gatewayLive(new NextRequest("http://localhost/api/motec/live/stream?topic=sensor_data"), "motec"));
  const restored = events.filter(event => event.type === "latest");
  expect(restored[0].sample).toMatchObject({ hv_pack_v: 420, t: start });
  const firstAges = readingAges(restored[0].field_times_ms, restored[0].evaluated_at_ms);
  expect(firstAges.find(field => field.signal === "pack.hv_pack_v")?.stale).toBe(true);
  expect(firstAges.find(field => field.signal === "controls.apps1_travel")?.stale).toBe(false);
  const resumedAges = readingAges(restored[1].field_times_ms, restored[1].evaluated_at_ms);
  expect(resumedAges.find(field => field.signal === "pack.hv_pack_v")?.stale).toBe(false);
  expect(resumedAges.find(field => field.signal === "controls.apps1_travel")?.stale).toBe(true);
  const samples = events.filter(event => event.type === "sample").map(event => event.sample);
  expect(samples).toHaveLength(2);
  expect(samples[0]).toMatchObject({ t: start, hv_pack_v: null });
  expect(samples[0].values.controls_apps1_travel).toBe(0);
  expect(samples[1]).toMatchObject({ t: start + 10000, hv_pack_v: 430, hv_c: 50, power_kw: 21.5 });
  expect(samples[1].values.controls_apps1_travel).toBeUndefined();
  expect(events.some(event => event.type === "status" && event.recoverable)).toBe(true);
});

it("asks the gateway for the latest value per signal, not a raw window", async () => {
  vi.mocked(gatewayRequest).mockReset();
  vi.mocked(gatewayRequest).mockResolvedValue(feed([]));
  await (await gatewayLive(new NextRequest("http://localhost/api/motec/live/stream?topic=sensor_data"), "motec")).text();
  const paths = vi.mocked(gatewayRequest).mock.calls.map(([, path]) => path);
  // One upstream serves both the "latest" readouts and the live samples.
  expect(paths).toHaveLength(1);
  const query = JSON.parse(new URL(paths[0], "http://gateway").searchParams.get("query")!);
  expect(query).toMatchObject({ agg: "latest", t0: "", t1: "live" });
  expect(query.window_ms).toBeUndefined();
});

it("sends a value as a live sample only inside the live window", async () => {
  const edge = row("controls.apps1_travel", start - LIVE_SAMPLE_WINDOW_MS, 5);
  const old = row("pack.hv_pack_v", start - LIVE_SAMPLE_WINDOW_MS - 1, 420);
  vi.mocked(gatewayRequest).mockResolvedValue(feed([
    { type: "data", page: { data: [edge, old], evaluated_at_ms: start } },
  ]));
  const received = await messages(await gatewayLive(new NextRequest("http://localhost/api/kafka/stream?topics=sensor_data"), "kafka"));
  const samples = received.filter(event => event.topic === "sensor_data").map(event => JSON.parse(event.payload));
  expect(samples).toHaveLength(1);
  expect(samples[0].controls.apps1_travel).toBe(5);
  expect(samples[0].pack).toBeUndefined();
});
