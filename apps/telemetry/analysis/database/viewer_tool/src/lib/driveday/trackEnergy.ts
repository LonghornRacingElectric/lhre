import { pieces, type Seg } from "./segments";
import { interp, pctl } from "./math";
import type { Session } from "./session";

/** What the energy maths needs from a lap: time (ms from its start), distance along it (m) and DC bus power (kW, + from the pack, − regen). */
export interface EnergyLap { ch: { t: number[]; u: number[]; kw: number[] } }

/** Watt-hours drawn through one track segment on one lap: bus power times the time between fixes, for fixes inside the segment. */
export function segmentWh(L: EnergyLap, s: Seg, RL: number): number {
  const { t, u, kw } = L.ch;
  const ps = pieces(s.a, s.len, RL);
  let wh = 0;
  for (let i = 0; i + 1 < u.length; i++) {
    const p0 = kw[i], p1 = kw[i + 1];
    if (!Number.isFinite(p0) || !Number.isFinite(p1)) continue;
    const dt = t[i + 1] - t[i];
    if (!(dt > 0)) continue;
    let mid = (u[i] + u[i + 1]) / 2;
    if (mid >= RL) mid -= RL;
    if (ps.some(([a, b]) => mid >= a && mid < b)) wh += ((p0 + p1) / 2) * dt / 3600; // kW × ms ÷ 3600 = Wh
  }
  return wh;
}

/** Wh through every segment of one lap. */
export const lapSegmentWh = (L: EnergyLap, segs: Seg[], RL: number): number[] => segs.map((s) => segmentWh(L, s, RL));

const sum = (a: number[]) => a.reduce((x, y) => x + y, 0);

/** Average energy per traversal: the mean of each segment's Wh over the given laps. */
export function meanPerTraversal(perLap: number[][], segCount: number): number[] {
  return Array.from({ length: segCount }, (_, j) => (perLap.length ? sum(perLap.map((row) => row[j])) / perLap.length : NaN));
}

/** Prediction for lap k: each segment's average over every OTHER lap. The error is actual minus predicted, in Wh. */
export function predictionErrors(perLap: number[][], segCount: number) {
  return perLap.map((row, k) => {
    const others = perLap.filter((_, i) => i !== k);
    const predicted = meanPerTraversal(others, segCount);
    const error = row.map((v, j) => (others.length ? v - predicted[j] : NaN));
    const actualTotal = sum(row);
    const predictedTotal = others.length ? sum(predicted) : NaN;
    return { predicted, error, actualTotal, predictedTotal, totalError: actualTotal - predictedTotal };
  });
}

/** Root-mean-square of the finite values. */
export const rms = (v: number[]) => {
  const f = v.filter(Number.isFinite);
  return f.length ? Math.sqrt(sum(f.map((x) => x * x)) / f.length) : NaN;
};

export interface DriverEnergy { driver: string; laps: number; whPerLap: number; whPerKm: number }

/** Average consumption per driver over every timed lap supplied, with Wh per km using the route length. */
export function driverConsumption(entries: { driver: string; perLap: number[][] }[], RL: number): DriverEnergy[] {
  const by = new Map<string, number[]>();
  for (const e of entries) {
    const key = e.driver.trim() || "Unknown";
    const totals = by.get(key) ?? [];
    e.perLap.forEach((row) => totals.push(sum(row)));
    by.set(key, totals);
  }
  return [...by].map(([driver, totals]) => {
    const whPerLap = sum(totals) / totals.length;
    return { driver, laps: totals.length, whPerLap, whPerKm: RL > 0 ? whPerLap / (RL / 1000) : NaN };
  }).sort((a, b) => a.whPerLap - b.whPerLap);
}

/* Per-session cache for the map labels and the colour scale. */
const cache = new WeakMap<Session, { perLap: Map<object, number[]>; mean: number[]; peak: number }>();
export function sessionSegEnergy(s: Session) {
  let c = cache.get(s);
  if (!c) {
    const perLap = new Map<object, number[]>();
    s.runs.forEach((l) => perLap.set(l, lapSegmentWh(l, s.segs, s.RL)));
    const mean = meanPerTraversal([...perLap.values()], s.segs.length);
    const peak = Math.max(1, ...s.laps.flatMap((l) => l.ch.kw.filter(Number.isFinite)));
    c = { perLap, mean, peak };
    cache.set(s, c);
  }
  return c;
}

/** Cumulative Wh at every fix of a lap (NaN power counts as zero). */
export function cumulativeWh(L: EnergyLap): number[] {
  const { t, kw } = L.ch;
  const cum = [0];
  for (let i = 0; i + 1 < t.length; i++) {
    const p0 = Number.isFinite(kw[i]) ? kw[i] : 0;
    const p1 = Number.isFinite(kw[i + 1]) ? kw[i + 1] : 0;
    cum.push(cum[i] + (((p0 + p1) / 2) * (t[i + 1] - t[i])) / 3600);
  }
  return cum;
}

export interface EnergyVsAverage {
  cum: number[];      // Wh used so far, at each fix
  delta: number[];    // Wh used so far minus the other laps' average at the same distance
  rate: number[];     // extra Wh per 100 m over a short window: > 0 means spending more than the average lap here
  scale: number;      // |rate| that gets the strongest colour
}

const cumCache = new WeakMap<object, number[]>();
const cumOf = (l: EnergyLap) => { let c = cumCache.get(l); if (!c) { c = cumulativeWh(l); cumCache.set(l, c); } return c; };
const vsCache = new WeakMap<object, { runs: number; value: EnergyVsAverage | null }>();

/** Where one lap spends more or less energy than the session's other timed laps, by distance. Null with no other lap to compare with. */
export function energyVsAverage(s: Session, L: { ch: EnergyLap["ch"] }): EnergyVsAverage | null {
  const hit = vsCache.get(L);
  if (hit && hit.runs === s.runs.length) return hit.value;
  const others = s.runs.filter((l) => l !== (L as unknown));
  let value: EnergyVsAverage | null = null;
  if (others.length) {
    const { u } = L.ch;
    const cum = cumOf(L);
    const delta = u.map((d, i) => cum[i] - others.reduce((a, o) => a + interp(o.ch.u, cumOf(o), d), 0) / others.length);
    const w = 6;
    const rate = u.map((_, i) => {
      const a = Math.max(0, i - w), b = Math.min(u.length - 1, i + w);
      return u[b] > u[a] ? ((delta[b] - delta[a]) / (u[b] - u[a])) * 100 : 0;
    });
    const scale = Math.max(0.05, pctl(rate.map(Math.abs), 0.9));
    value = { cum, delta, rate, scale };
  }
  vsCache.set(L, { runs: s.runs.length, value });
  return value;
}
