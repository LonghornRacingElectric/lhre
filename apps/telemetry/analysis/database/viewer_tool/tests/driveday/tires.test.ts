import { describe, expect, it } from "vitest";
import { CORNERS, delta, innerOuterSpread, liveReadings, meanTemp, parseTireData, sampleTireData, tireClock, tireInsights } from "../../src/lib/driveday/tires";

describe("sampleTireData", () => {
  const d = sampleTireData();

  it("is deterministic and labelled as sample data", () => {
    expect(d.source).toBe("sample");
    expect(sampleTireData()).toEqual(d);
  });

  it("has before and after pressure and three-point temperature for every tire of every run", () => {
    expect(d.runs.length).toBeGreaterThanOrEqual(4);
    for (const r of d.runs) {
      for (const c of CORNERS) {
        for (const reading of [r.before[c], r.after[c]]) {
          expect(reading.psi).toBeGreaterThan(5);
          expect(reading.psi).toBeLessThan(25);
          for (const t of [reading.temp.inner, reading.temp.mid, reading.temp.outer]) expect(t).toBeGreaterThan(15);
        }
      }
    }
  });

  it("heats and pressurises tires during a run, and keeps temperatures in a believable range", () => {
    for (const r of d.runs) {
      for (const c of CORNERS) {
        expect(delta(r.before[c].psi, r.after[c].psi)).toBeGreaterThan(0.5);
        expect(meanTemp(r.after[c].temp)!).toBeGreaterThan(meanTemp(r.before[c].temp)! + 15);
        expect(meanTemp(r.after[c].temp)!).toBeLessThan(110);
      }
    }
  });

  it("hardens the rubber and wears it over the day", () => {
    for (const c of CORNERS) {
      expect(d.day.shoreEnd[c]!).toBeGreaterThan(d.day.shoreStart[c]!);
      expect(d.day.wearEndMm[c]!).toBeGreaterThan(d.day.wearStartMm[c]!);
    }
  });
});

describe("parseTireData", () => {
  it("returns nothing for junk or empty input", () => {
    expect(parseTireData(null)).toBeUndefined();
    expect(parseTireData("x")).toBeUndefined();
    expect(parseTireData({})).toBeUndefined();
    expect(parseTireData({ runs: [], day: {} })).toBeUndefined();
  });

  it("keeps usable numbers, nulls the rest and sorts runs", () => {
    const parsed = parseTireData({
      runs: [
        { run: 2, before: { FL: { psi: 12, temp: { inner: 30, mid: "hot", outer: 31 } } }, after: {} },
        { run: 1, before: {}, after: { FR: { psi: Infinity } } },
      ],
      day: { shoreStart: { FL: 62 }, wearEndMm: { FL: 0.4 } },
    })!;
    expect(parsed.source).toBe("trackside");
    expect(parsed.runs.map((r) => r.run)).toEqual([1, 2]);
    expect(parsed.runs[1].before.FL.psi).toBe(12);
    expect(parsed.runs[1].before.FL.temp.mid).toBeNull();
    expect(parsed.runs[0].after.FR.psi).toBeNull();
    expect(parsed.day.shoreStart.FL).toBe(62);
    expect(parsed.day.shoreEnd.FL).toBeNull();
  });

  it("accepts a day with hardness and wear but no runs", () => {
    expect(parseTireData({ day: { shoreEnd: { RR: 66 } } })?.runs).toEqual([]);
  });
});

describe("helpers", () => {
  it("averages the temperatures present and spreads inner against outer", () => {
    expect(meanTemp({ inner: 60, mid: 50, outer: null })).toBe(55);
    expect(meanTemp({ inner: null, mid: null, outer: null })).toBeNull();
    expect(innerOuterSpread({ inner: 70, mid: 65, outer: 62 })).toBe(8);
    expect(innerOuterSpread({ inner: 70, mid: 65, outer: null })).toBeNull();
    expect(delta(1, 3)).toBe(2);
    expect(delta(null, 3)).toBeNull();
  });
});

describe("tireInsights", () => {
  const base = () => {
    const d = sampleTireData();
    return d;
  };

  it("says nothing for a run that does not exist", () => {
    expect(tireInsights(base(), 99, "FL")).toEqual([]);
  });

  it("flags a hot inside edge as a camber hint and an even tread as fine", () => {
    const d = base();
    d.runs[0].after.FL.temp = { inner: 80, mid: 72, outer: 64 };
    expect(tireInsights(d, 0, "FL").some((n) => n.level === "warn" && /negative camber/.test(n.text) && /Inside/.test(n.text))).toBe(true);
    d.runs[0].after.FL.temp = { inner: 70, mid: 70, outer: 70 };
    expect(tireInsights(d, 0, "FL").some((n) => n.level === "info" && /Even across the tread/.test(n.text))).toBe(true);
  });

  it("reads a hot middle as too much pressure and hot edges as too little", () => {
    const d = base();
    d.runs[0].after.FR.temp = { inner: 60, mid: 72, outer: 60 };
    expect(tireInsights(d, 0, "FR").some((n) => /pressure is probably too high/i.test(n.text))).toBe(true);
    d.runs[0].after.FR.temp = { inner: 72, mid: 60, outer: 72 };
    expect(tireInsights(d, 0, "FR").some((n) => /pressure is probably too low/i.test(n.text))).toBe(true);
  });

  it("calls out a big pressure rise, fast hardening and fast wear", () => {
    const d = base();
    d.runs[0].before.RL.psi = 10;
    d.runs[0].after.RL.psi = 14;
    d.day.shoreStart.RL = 60;
    d.day.shoreEnd.RL = 68;
    d.day.wearStartMm.RL = 0;
    d.day.wearEndMm.RL = 2;
    const text = tireInsights(d, 0, "RL").map((n) => n.text).join(" | ");
    expect(text).toMatch(/Pressure rose 4\.0 psi/);
    expect(text).toMatch(/hardened 8\.0 Shore A/);
    expect(text).toMatch(/faster than the other three/);
  });

  it("handles missing readings without throwing", () => {
    const d = base();
    d.runs[0].after.FL = { psi: null, temp: { inner: null, mid: null, outer: null } };
    expect(() => tireInsights(d, 0, "FL")).not.toThrow();
  });
});

describe("following the timeline", () => {
  const d = sampleTireData(4);

  it("shares the day evenly between runs when they carry no times", () => {
    expect(tireClock(d, 0, 0, 4000)).toEqual({ index: 0, progress: 0 });
    const mid = tireClock(d, 1500, 0, 4000);
    expect(mid.index).toBe(1);
    expect(mid.progress).toBeCloseTo(0.5, 5);
    expect(tireClock(d, 4000, 0, 4000).index).toBe(3);
  });

  it("uses run start and end times when every run has them", () => {
    const timed = { ...d, runs: d.runs.map((r, i) => ({ ...r, t0: i * 1000 + 100, t1: i * 1000 + 900 })) };
    const c = tireClock(timed, 2700, 0, 4000);
    expect(c.index).toBe(2);
    expect(c.progress).toBeCloseTo(0.75, 5);
  });

  it("builds readings from before to after through a run", () => {
    const r = d.runs[0];
    expect(liveReadings(r, 0).FL).toEqual(r.before.FL);
    expect(liveReadings(r, 1).FL.psi).toBeCloseTo(r.after.FL.psi!, 9);
    const half = liveReadings(r, 0.5).FL.temp.mid!;
    expect(half).toBeGreaterThan(r.before.FL.temp.mid!);
    expect(half).toBeLessThan(r.after.FL.temp.mid!);
  });
});
