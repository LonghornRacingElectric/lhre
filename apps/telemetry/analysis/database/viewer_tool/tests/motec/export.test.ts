// The files that an engineer opens in MoTeC i2 or a spreadsheet after a drive.
// The query gateway is a stand-in. The readers below follow the public .ld and
// .zip layouts, not the writers in src/, so a wrong offset fails here.
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { crc32 } from "node:zlib";
import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { GET } from "../../src/app/api/motec/export/download/route";
import { POST } from "../../src/app/api/motec/export/route";
import { exportLiveLap } from "../../src/lib/motec/live";
import { getSettings } from "../../src/lib/motec/config";

const START = Date.UTC(2026, 10, 14, 20, 5, 9);

function readLd(file: Buffer) {
  const text = (at: number, size: number) => file.subarray(at, at + size).toString("latin1").split("\0")[0];
  const channels: Record<string, { unit: string; hz: number; values: number[] }> = {};
  for (let at = file.readUInt32LE(8), before = 0; at;) {
    expect(file.readUInt32LE(at)).toBe(before);
    const [data, count] = [file.readUInt32LE(at + 8), file.readUInt32LE(at + 12)];
    // 0x07 with 4 bytes is a 32-bit float. Shift 0, multiplier 1, scale 1 and 0 decimals leave it as it is.
    expect([18, 20].map((o) => file.readUInt16LE(at + o))).toEqual([0x07, 4]);
    expect([24, 26, 28].map((o) => file.readUInt16LE(at + o)).concat(file.readInt16LE(at + 30))).toEqual([0, 1, 1, 0]);
    channels[text(at + 32, 32)] = {
      unit: text(at + 72, 12), hz: file.readUInt16LE(at + 22),
      values: Array.from({ length: count }, (_, i) => file.readFloatLE(data + 4 * i)),
    };
    [before, at] = [at, file.readUInt32LE(at + 4)];
  }
  const event = file.readUInt32LE(36);
  const venue = file.readUInt32LE(event + 1152);
  return {
    channels, date: text(94, 16), time: text(126, 16), driver: text(158, 64), vehicle: text(222, 64), venue: text(350, 64),
    event: text(event, 64), session: text(event + 64, 64), comment: text(event + 128, 1024),
    venueAgain: text(venue, 64), vehicleAgain: text(file.readUInt16LE(venue + 1098), 64),
  };
}

function readZip(file: Buffer) {
  const end = file.length - 22;
  expect(file.readUInt32LE(end)).toBe(0x06054b50);
  const files: Record<string, Buffer> = {};
  let at = file.readUInt32LE(end + 16);
  for (let left = file.readUInt16LE(end + 10); left > 0; left--) {
    expect(file.readUInt32LE(at)).toBe(0x02014b50);
    const [crc, size, nameSize, local] = [file.readUInt32LE(at + 16), file.readUInt32LE(at + 24), file.readUInt16LE(at + 28), file.readUInt32LE(at + 42)];
    expect(file.readUInt32LE(local)).toBe(0x04034b50);
    const body = local + 30 + file.readUInt16LE(local + 26) + file.readUInt16LE(local + 28);
    const data = file.subarray(body, body + size);
    expect(crc32(data)).toBe(crc);
    files[file.subarray(at + 46, at + 46 + nameSize).toString()] = data;
    at += 46 + nameSize;
  }
  return files;
}

const beacons = (ldx: Buffer) => [...ldx.toString().matchAll(/ClassName="(\w+)".*?Time="([\d.]+)"/g)].map((m) => [m[1], Number(m[2]) / 1e6]);

type Reading = [signal: string, atS: number, value: unknown];
let readings: Reading[];
let status: unknown[];
let folder: string;

const signal = (name: string, unit: string | null, aggregates = ["mean", "last"], repeated = false) =>
  ({ signal: name, group: name.split(".")[0], value_type: "float", repeated, unit, rate_hz: 10, aggregates });
const CATALOG = {
  schema_version: "1",
  signals: [signal("controls.motor_speed", "rpm"), signal("thermal.motor_temp", "C"), signal("dynamics.gps", "deg", ["last"], true)],
};

beforeEach(async () => {
  folder = await mkdtemp(path.join(os.tmpdir(), "motec-export-"));
  vi.stubEnv("EXPORT_DIR", path.join(folder, "exports"));
  vi.stubEnv("TRACK_DIR", path.join(folder, "tracks"));
  vi.stubEnv("CHANNEL_CHART_DIR", path.join(folder, "charts"));
  vi.stubEnv("QUERY_API_TOKEN", "test");
  status = [];
  vi.stubGlobal("fetch", async (url: string, init: { body?: string }) => {
    const route = new URL(url).pathname;
    if (route === "/v1/signals") return Response.json(CATALOG);
    if (route === "/v1/car-status") return Response.json({ data: status });
    const query = JSON.parse(init.body!);
    const data = readings
      .filter(([name, at]) => query.signals.includes(name) && START + at * 1000 >= Date.parse(query.t0) && START + at * 1000 < Date.parse(query.t1))
      .map(([name, at, value]) => ({ ts: new Date(START + at * 1000).toISOString(), session_start_ms: String(START), signal: name, value }));
    return Response.json({ data, next_page_token: null });
  });
});
afterEach(async () => { vi.unstubAllGlobals(); vi.unstubAllEnvs(); await rm(folder, { recursive: true }); });

async function exportDrive(options: Record<string, unknown> = {}, seconds = 2) {
  const response = await POST(new NextRequest("http://viewer/api/motec/export", {
    method: "POST",
    body: JSON.stringify({
      car: "artemis", export_type: "motec", channel_keys: ["motor_rpm", "motor_temp"], frequency_hz: 10,
      segments: [{ id: "s1", label: "Endurance", start_ms: START, end_ms: START + seconds * 1000 }], ...options,
    }),
  }));
  const body = await response.json();
  if (!response.ok) return { error: body.error, status: response.status, files: {} as Record<string, Buffer>, body };
  const download = await GET(new NextRequest(`http://viewer${body.download_url}`));
  const files = readZip(Buffer.from(await download.arrayBuffer()));
  expect(Object.keys(files)).toEqual(body.files);
  return { error: null, status: 200, files, body };
}
const only = (files: Record<string, Buffer>, ending: string) => files[Object.keys(files).find((name) => name.endsWith(ending))!];

const motor = (from: number, to: number): Reading[] =>
  Array.from({ length: Math.round((to - from) * 10) + 1 }, (_, i) => ["controls.motor_speed", from + i / 10, 1000 * from + 100 * i]);

it("writes a log that MoTeC reads with the right values, units, rate and labels", async () => {
  readings = [...motor(0, 1.9), ["thermal.motor_temp", 0, 40], ["thermal.motor_temp", 1, 50], ["thermal.motor_temp", 1.9, 59]];
  const { files } = await exportDrive({ metadata: { driver: "Bevo", venue: "COTA", event: "FSAE", long_comment: "wet" } });
  const log = readLd(only(files, ".ld"));
  expect(log).toMatchObject({
    date: "14/11/2026", time: "20:05:09", driver: "Bevo", vehicle: "Artemis", vehicleAgain: "Artemis",
    venue: "COTA", venueAgain: "COTA", event: "FSAE", session: "Endurance", comment: "wet",
  });
  expect(Object.keys(log.channels)).toEqual(["Motor Speed", "Motor Temp"]);
  const rpm = log.channels["Motor Speed"];
  expect([rpm.unit, rpm.hz]).toEqual(["rpm", 10]);
  expect(rpm.values[5]).toBeCloseTo(500, 3);
  expect(rpm.values[19]).toBeCloseTo(1900, 3);
  // The temperature came once a second. Between two readings it is on the line that joins them.
  expect(log.channels["Motor Temp"].values[5]).toBeCloseTo(45, 3);
  expect(log.channels["Motor Temp"].unit).toBe("C");
});

it("puts the lap markers on the same clock as the data when the data starts late", async () => {
  // The range starts 3 s before the first packet. The car crosses the line at 5 s, at 5000 rpm.
  // It crosses the split at 7 s, turns back, and crosses the split and the line again.
  const east = [-1.5, -0.5, 0.5, 1.5, 2.5, 1.5, 0.5, -0.5];
  readings = [...motor(3, 10), ...east.map((x, i): Reading => ["dynamics.gps", 3 + i, [30.0, -97.0 + x * 1e-4]])];
  await mkdir(path.join(folder, "tracks"));
  await writeFile(path.join(folder, "tracks", "cota.json"), JSON.stringify({ name: "COTA", slug: "cota", notes: "", gates: [
    { id: "sf", label: "S/F", role: "start_finish", lat1: 29.9, lon1: -97, lat2: 30.1, lon2: -97 },
    { id: "s1", label: "S1", role: "split", lat1: 29.9, lon1: -96.9998, lat2: 30.1, lon2: -96.9998 },
  ] }));
  const { files } = await exportDrive({ track_slug: "cota" }, 11);
  const marks = beacons(only(files, ".ldx"));
  expect(marks).toEqual([["BCN", 5], ["SPLTBCN", 7], ["SPLTBCN", 8], ["BCN", 10]]);
  expect(only(files, ".ldx").toString()).toContain('Id="Total Laps" Value="3"');
  const { values, hz } = readLd(only(files, ".ld")).channels["Motor Speed"];
  expect(values[marks[0][1] as number * hz]).toBeCloseTo(5000, 2);
});

it("keeps a slow channel at its own time in a CSV row", async () => {
  readings = [...motor(0, 4), ...[0, 1, 2, 3, 4].map((at): Reading => ["thermal.motor_temp", at, 40 + 10 * at])];
  const { files } = await exportDrive({ export_type: "csv", frequency_hz: null }, 5);
  const [head, ...rows] = only(files, ".csv").toString().trim().split("\r\n").map((line) => line.split(","));
  expect(head).toEqual(["timestamp_ms", "elapsed_s", "Motor Speed (rpm)", "Motor Temp (C)"]);
  const at2s = rows.find((row) => row[1] === "2")!.map(Number);
  expect(at2s).toEqual([START + 2000, 2, 2000, 60]);
});

it("uses the units of the chosen channel chart", async () => {
  readings = motor(0, 1.9);
  await mkdir(path.join(folder, "charts"));
  await writeFile(path.join(folder, "charts", "team.json"), JSON.stringify({ name: "Team", slug: "team", notes: "",
    entries: [{ channel_name: " motor  SPEED ", quantity_type: "", unit: "1/min", notes: "" }] }));
  const { files } = await exportDrive({ channel_chart_slug: "team" });
  expect(readLd(only(files, ".ld")).channels["Motor Speed"].unit).toBe("1/min");
});

it("says when the car moved, inside the exported range only", async () => {
  readings = motor(0, 9);
  status = [
    { state: "READY", start_time: String(START - 60000), end_time: String(START + 2000), active_faults: null },
    { state: "MOVING", start_time: String(START + 2000), end_time: String(START + 6000), active_faults: "BMS,IMD" },
    { state: "MOVING", start_time: String(START + 7000), end_time: null, active_faults: "" },
  ];
  const report = JSON.parse(only((await exportDrive({}, 10)).files, ".status.json").toString());
  expect(report).toMatchObject({ car: "artemis", window_duration_s: 10, moving_s: 7 });
  expect(report.segments.map((s: any) => [s.state, s.start_s, s.end_s, s.active_faults])).toEqual([
    ["READY", 0, 2, []], ["MOVING", 2, 6, ["BMS", "IMD"]], ["MOVING", 7, 10, []],
  ]);
});

it("gives each export its own file, so a second one does not replace the first", async () => {
  readings = motor(0, 2);
  const first = await exportDrive();
  const others = [await exportDrive(), await exportDrive()];
  expect(new Set([first, ...others].map((each) => each.body.export_id)).size).toBe(3);
  const kept = await GET(new NextRequest(`http://viewer${first.body.download_url}`));
  expect(kept.status).toBe(200);
});

it("refuses a range that is empty, backwards or longer than the limit", async () => {
  readings = [];
  const segment = (from: number, to: number) => ({ segments: [{ id: "s", start_ms: START + from, end_ms: START + to }] });
  expect(await exportDrive({ segments: [] })).toMatchObject({ status: 400, error: "No export segments were selected." });
  expect((await exportDrive(segment(1000, 1000))).error).toContain("invalid time range");
  expect((await exportDrive(segment(0, 30 * 60 * 1000 + 1))).error).toContain("too large");
});

it.each(["../secrets", "a/b", "a\\b", ""])("does not serve %j from outside the export folder", async (id) => {
  const response = await GET(new NextRequest(`http://viewer/api/motec/export/download?id=${encodeURIComponent(id)}`));
  expect(response.status).toBe(400);
});

it("writes a live lap with a marker at each end", async () => {
  const samples = [2, 0, 1].map((at) => ({ t: START + at * 1000, values: { motor_rpm: 1000 * at, brake_temp: 90 } }));
  const result = await exportLiveLap({ car: "artemis", lap_label: "Lap 3", frequency_hz: 2, samples }, getSettings("artemis"));
  const files = readZip(await readFile(result.zip_path));
  const log = readLd(only(files, ".ld"));
  expect(log.channels["Motor RPM"]).toMatchObject({ unit: "rpm", hz: 2, values: [0, 500, 1000, 1500, 2000] });
  expect(log.channels["Brake Temp"].unit).toBe("C");
  expect(log.session).toBe("Lap 3");
  expect(beacons(only(files, ".ldx"))).toEqual([["BCN", 0], ["BCN", 2]]);
});
