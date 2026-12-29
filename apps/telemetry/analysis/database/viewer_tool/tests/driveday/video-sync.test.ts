import { describe, expect, it } from "vitest";
import { frame, projWith } from "../../src/lib/driveday/convert";
import { videoTime } from "../../src/lib/driveday/video";
import { describeChecks, offsetFromClipSync, syncTelemetry, usableSync } from "../../src/lib/driveday/video-sync";

const lat0 = 30.1389, lon0 = -97.6341;
const lap = (t0: number, t: number[], pts: number[][]) => ({ t0, ch: { t }, pts });

describe("syncTelemetry", () => {
  it("turns lap fixes back into the latitude and longitude that made them", () => {
    const f = frame(lat0, lon0), project = projWith(f);
    const fixes = [[30.1391, -97.634], [30.1395, -97.6335], [30.14, -97.633]];
    const pts = fixes.map(([la, lo]) => [...project({ t: 0, lat: la, lon: lo }), 7.5, 0, 0]);
    const tel = syncTelemetry([lap(1_796_750_000_000, [0, 100, 200], pts)], lat0, lon0);
    expect(tel.t_s).toEqual([1_796_750_000, 1_796_750_000.1, 1_796_750_000.2]);
    fixes.forEach(([la, lo], i) => { expect(tel.lat[i]).toBeCloseTo(la, 9); expect(tel.lon[i]).toBeCloseTo(lo, 9); });
    expect(tel.speed_mps).toEqual([7.5, 7.5, 7.5]);
  });

  it("orders laps, and drops repeated and backward times and fixes with no position", () => {
    const a = lap(10_000, [0, 1000, 2000], [[0, 0, 1], [1, 0, 1], [2, 0, 1]]);
    const b = lap(12_000, [0, 500, 1000], [[3, 0, 2], [NaN, 0, 2], [4, 0, 2]]);
    const tel = syncTelemetry([b, a], lat0, lon0);
    // a ends at 12.000 s, which b repeats; b's second fix has no position
    expect(tel.t_s).toEqual([10, 11, 12, 13]);
    expect(tel.speed_mps).toEqual([1, 1, 1, 2]);
  });

  it("leaves a missing speed at zero, because the sync tool does not read null", () => {
    const tel = syncTelemetry([lap(0, [0], [[0, 0, NaN]])], lat0, lon0);
    expect(tel.speed_mps).toEqual([0]);
  });
});

describe("offsetFromClipSync", () => {
  it("puts telemetry at the video time that the clip clock gives", () => {
    const sessionT0Ms = 1_796_750_900_000, clipT0 = 1_796_750_894.5;
    const offset = offsetFromClipSync(sessionT0Ms, clipT0);
    expect(offset).toBeCloseTo(5.5, 9);
    // A sample 20 s into the session is at packet time T0 + 20 s, which is 25.5 s into the clip.
    expect(videoTime(20_000, offset, 600).time).toBeCloseTo(25.5, 9);
  });

  it("is negative when the recording starts after the session", () => {
    expect(offsetFromClipSync(1_000_000, 1100)).toBeCloseTo(-100, 9);
    expect(videoTime(0, -100, 600).inRange).toBe(false);
  });
});

describe("sync results", () => {
  it("describes each check, with what a failed one needs", () => {
    const lines = describeChecks({ speed_corr: [0.97, true], yaw_corr: [0.62, false], speed_vs_yaw_s: [null, false], gps_track_rms_m: [1.8, true] });
    expect(lines.map((l) => l.text)).toEqual([
      "Speed correlation 0.97",
      "Yaw correlation 0.62 (needs at least 0.85)",
      "Speed and yaw lag differ by not measured (needs at most 0.3 s)",
      "GPS track distance 1.8 m",
    ]);
    expect(lines.map((l) => l.pass)).toEqual([true, false, false, true]);
  });

  it("uses a failed fit as an approximate offset, and nothing when no time was found", () => {
    expect(usableSync({ ok: false, checks: {}, clip_t0_logger_s: 1796750894.5 })).toBe(true);
    expect(usableSync({ ok: false, checks: {}, error: "no GPS" })).toBe(false);
    expect(usableSync({ ok: true, checks: {}, clip_t0_logger_s: NaN })).toBe(false);
    expect(usableSync(undefined)).toBe(false);
  });
});
