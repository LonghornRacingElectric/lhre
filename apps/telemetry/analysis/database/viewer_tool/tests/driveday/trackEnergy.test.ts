import { describe, expect, it } from "vitest";
import { cumulativeWh, energyVsAverage, driverConsumption, lapSegmentWh, meanPerTraversal, predictionErrors, rms, segmentWh } from "../../src/lib/driveday/trackEnergy";
import type { Seg } from "../../src/lib/driveday/segments";

/* A 1000 m loop sampled every 100 ms at 20 m/s: 10 kW in the first half, −4 kW (regen) in the second. */
const RL = 1000;
const lap = (kwA: number, kwB: number) => {
  const n = 51;
  const t = Array.from({ length: n }, (_, i) => i * 1000);        // 1 s steps, 20 m each
  const u = Array.from({ length: n }, (_, i) => i * 20);
  const kw = u.map((d) => (d < 500 ? kwA : kwB));
  return { ch: { t, u, kw } };
};
const segs: Seg[] = [
  { a: 0, len: 500, type: "s", dir: 0, name: "Str 1" },
  { a: 500, len: 500, type: "c", dir: 1, name: "T1" },
];

describe("track energy", () => {
  it("integrates bus power over time inside each segment", () => {
    // 24 s at 10 kW plus the one second that straddles 500 m (average 3 kW), and 25 s at −4 kW
    expect(segmentWh(lap(10, -4), segs[0], RL)).toBeCloseTo(((24 * 10 + 3) * 1000) / 3600, 1);
    expect(segmentWh(lap(10, -4), segs[1], RL)).toBeCloseTo((-4 * 25 * 1000) / 3600, 0);
  });
  it("splits a lap exactly across its segments", () => {
    const total = lapSegmentWh(lap(10, -4), segs, RL).reduce((a, v) => a + v, 0);
    const { kw } = lap(10, -4).ch;
    const whole = kw.slice(0, -1).reduce((a, v, i) => a + ((v + kw[i + 1]) / 2) * 1000 / 3600, 0);
    expect(total).toBeCloseTo(whole, 3);
  });
  it("ignores fixes with no power reading", () => {
    const L = lap(10, 10);
    L.ch.kw[3] = NaN;
    expect(Number.isFinite(segmentWh(L, segs[0], RL))).toBe(true);
  });
  it("averages per traversal and predicts each lap from the others", () => {
    const rows = [[10, -2], [12, -2], [14, -2]];
    expect(meanPerTraversal(rows, 2)).toEqual([12, -2]);
    const e = predictionErrors(rows, 2);
    expect(e[0].predicted).toEqual([13, -2]);      // mean of laps 2 and 3
    expect(e[0].error).toEqual([-3, 0]);           // 10 − 13
    expect(e[2].totalError).toBeCloseTo(14 - 2 - (11 - 2));
    expect(rms([3, -3])).toBe(3);
  });
  it("has no prediction from a single lap", () => {
    const e = predictionErrors([[10, -2]], 2);
    expect(Number.isNaN(e[0].error[0])).toBe(true);
    expect(Number.isNaN(e[0].totalError)).toBe(true);
  });
  it("groups consumption by driver, lowest first", () => {
    const out = driverConsumption([
      { driver: "Ava", perLap: [[10, 10], [12, 10]] },
      { driver: "Ben", perLap: [[20, 10]] },
      { driver: "Ava", perLap: [[8, 10]] },
    ], 1000);
    expect(out.map((d) => d.driver)).toEqual(["Ava", "Ben"]);
    expect(out[0]).toMatchObject({ laps: 3, whPerLap: (20 + 22 + 18) / 3 });
    expect(out[0].whPerKm).toBeCloseTo(out[0].whPerLap);
  });
});

describe("energy against the other laps", () => {
  const a = lap(20, -4), b = lap(10, -4), c = lap(10, -4);
  const session = { runs: [a, b, c] } as never;
  it("accumulates Wh along the lap", () => {
    const cum = cumulativeWh(a);
    expect(cum[0]).toBe(0);
    expect(cum[cum.length - 1]).toBeCloseTo(lapSegmentWh(a, segs, RL).reduce((x, y) => x + y, 0), 3);
  });
  it("flags the stretch where a lap spends more than the others, and not the rest", () => {
    const e = energyVsAverage(session, a)!;
    const at = (d: number) => e.rate[Math.round(d / 20)];
    expect(at(200) > 0).toBe(true);        // 20 kW against 10 kW
    expect(Math.abs(at(800))).toBeCloseTo(0, 6);  // same regen as the rest
    expect(e.delta[e.delta.length - 1] > 0).toBe(true);
  });
  it("says nothing for a lap with no other lap to compare with", () => {
    expect(energyVsAverage({ runs: [a] } as never, a)).toBe(null);
  });
});
