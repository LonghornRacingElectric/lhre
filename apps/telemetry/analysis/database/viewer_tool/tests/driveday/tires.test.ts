import { describe, expect, it } from "vitest";
import { CORNERS, delta, heatHsl, innerOuterSpread, liveReadings, meanTemp, parseTireData, sampleTireData, tireClock, tireDataForCourse, tireInsights, tireReadings, tireRunStart } from "../../src/lib/driveday/tires";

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
    expect(parseTireData({ runs: [{ before: {}, after: {} }], day: {} })).toBeUndefined();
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

  it("keeps reading-bearing runs when empty runs have no readings", () => {
    const parsed = parseTireData({
      runs: [{ before: {}, after: {} }, { before: {}, after: { FL: { psi: 11 } } }],
      day: {},
    });
    expect(parsed?.runs).toHaveLength(2);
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

  it("keeps missing readings missing at both timeline endpoints", () => {
    const run = sampleTireData(1).runs[0];
    run.before.FL = { psi: null, temp: { inner: null, mid: null, outer: null } };
    run.after.FL = { psi: null, temp: { inner: 65, mid: null, outer: 61 } };
    expect(liveReadings(run, 0).FL).toEqual(run.before.FL);
    expect(liveReadings(run, 1).FL).toEqual(run.after.FL);
  });

  it("returns the specified cool-to-hot colors and neutral missing color", () => {
    expect(heatHsl(null)).toEqual([215, 8, 30]);
    expect(heatHsl(0)).toEqual([215, 78, 48]);
    expect(heatHsl(25)).toEqual([215, 78, 48]);
    expect(heatHsl(60)).toEqual([50, 78, 48]);
    expect(heatHsl(95)).toEqual([0, 78, 44]);
    expect(heatHsl(150)).toEqual([0, 78, 44]);
  });

  it("keeps Before and After views fixed while timeline readings interpolate", () => {
    const run = sampleTireData(1).runs[0];
    expect(tireReadings(run, 0.8, "before")).toBe(run.before);
    expect(tireReadings(run, 0.2, "after")).toBe(run.after);
    expect(tireReadings(run, 0, "timeline")).toEqual(run.before);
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

  it("filters timed runs and seeks within the selected course", () => {
    const timed = {
      ...d,
      runs: d.runs.map((run, i) => ({ ...run, t0: i * 1000, t1: (i + 1) * 1000 })),
    };
    const course = tireDataForCourse(timed, 2000, 4000);
    expect(course.runs.map((run) => run.run)).toEqual([3, 4]);
    const selectedStart = tireRunStart(course, 0, 2000, 4000)!;
    expect(selectedStart).toBe(2000);
    expect(tireClock(course, selectedStart, 2000, 4000)).toEqual({ index: 0, progress: 0 });
  });

  it("keeps untimed runs together when course timestamps are unavailable", () => {
    expect(tireDataForCourse(d, 2000, 4000)).toBe(d);
  });

  it("seeks by the same even-run fallback when timestamps are mixed", () => {
    const mixed = { ...d, runs: d.runs.map((r, i) => i === 0 ? { ...r, t0: 100, t1: 200 } : r) };
    const start = tireRunStart(mixed, 2, 1000, 5000)!;
    expect(start).toBe(3000);
    expect(tireClock(mixed, start, 1000, 5000).index).toBe(2);
  });

  it("selects the next run at a shared endpoint and keeps the final endpoint", () => {
    const timed = {
      ...d,
      runs: d.runs.slice(0, 2).map((r, i) => ({ ...r, t0: 1000 * i, t1: 1000 * (i + 1) })),
    };
    const boundary = tireClock(timed, 1000, 0, 2000);
    expect(boundary).toEqual({ index: 1, progress: 0 });
    expect(liveReadings(timed.runs[boundary.index], boundary.progress).FL).toEqual(timed.runs[1].before.FL);
    expect(tireClock(timed, 2000, 0, 2000)).toEqual({ index: 1, progress: 1 });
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
