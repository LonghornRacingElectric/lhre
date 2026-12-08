import { describe, expect, it } from "vitest";
import { convertSession } from "../../src/lib/driveday/convert";
import { rebuildRun } from "../../src/lib/driveday/rebuild";
import { ggMetrics, lapsToGGInput, type GGPoint } from "../../src/lib/driveday/gg";
import { synthSession } from "./fixtures/synth";

/* The viewer opens every run through rebuildRun, so the inertial channels have to survive it, aligned with the rebuilt samples. */

describe("inertial channels through conversion and rebuilding", () => {
  const J = synthSession({ laps: 5 });
  J.sampleTail = J.sampleTail.map((s, i) => ({ ...s, values: { ...s.values, imu_ax: (i % 7) * 0.1, imu_ay: 0.5, imu_az: 9.8 } }));
  const converted = convertSession(J, "imu.json", [])[0].D;
  const rebuilt = rebuildRun(converted);
  const laps = (D: typeof converted) => D.laps.filter((l) => l.kind === "lap");

  it("starts with inertial data on every timed lap", () => {
    expect(laps(converted).length).toBe(5);
    expect(laps(converted).every((l) => !!l.imu)).toBe(true);
  });

  it("keeps it on every lap after rebuilding, one value per rebuilt sample", () => {
    expect(laps(rebuilt).length).toBe(5);
    for (const l of laps(rebuilt)) {
      expect(l.imu).toBeTruthy();
      expect(l.imu!.t).toEqual(l.ch.t);
      for (const k of ["imu_ax", "imu_ay", "imu_az"] as const) expect(l.imu!.ch[k]!.length).toBe(l.ch.t.length);
      // boundary samples are interpolated between neighbours, so they stay finite and in range
      expect(l.imu!.ch.imu_az!.every((v) => Number.isFinite(v) && Math.abs(v - 9.8) < 1e-6)).toBe(true);
    }
  });

  it("gives the GG pipeline an input for the rebuilt run", () => {
    expect(lapsToGGInput(laps(rebuilt))).not.toBeNull();
  });
});

describe("metrics on a long drive day", () => {
  it("does not overflow the call stack with hundreds of thousands of samples", () => {
    const n = 300000;
    const pts: GGPoint[] = Array.from({ length: n }, (_, i) => ({ i, gx: 0.1, gy: 0.2, speed: i === n - 1 ? 31 : 10, tMs: i * 20, group: 0 }));
    const m = ggMetrics(pts);
    expect(m.maxSpeedMps).toBe(31);
    expect(m.samples).toBe(n);
  });
});
