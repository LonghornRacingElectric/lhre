/* Numbers and shapes taken from a GG result. All of it works on valid samples only. */

import { percentile } from "./signal";
import type { GGResult } from "./physics";

export interface GGPoint { i: number; gx: number; gy: number; speed: number; tMs: number; group: number }
export interface Extreme { value: number; i: number; gx: number; gy: number }

export interface GGMetrics {
  samples: number;
  /** Highest positive longitudinal G. */
  maxAccelG: Extreme | null;
  /** Largest braking G, reported as a positive magnitude. */
  maxBrakeG: Extreme | null;
  /** Highest positive lateral G (to the left). */
  maxLeftG: Extreme | null;
  /** Largest negative lateral G (to the right), reported as a positive magnitude. */
  maxRightG: Extreme | null;
  maxResultantG: Extreme | null;
  avgSpeedMps: number | null;
  maxSpeedMps: number | null;
}

/** Valid points of a result, optionally restricted to some of its groups (laps). */
export function validPoints(res: GGResult, groups?: ReadonlySet<number>, atSensor = false): GGPoint[] {
  const out: GGPoint[] = [];
  const X = atSensor ? res.gxRaw : res.gx, Y = atSensor ? res.gyRaw : res.gy;
  for (let i = 0; i < res.n; i++) {
    if (!res.valid[i]) continue;
    if (groups && !groups.has(res.group[i])) continue;
    out.push({ i, gx: X[i], gy: Y[i], speed: res.speed[i], tMs: res.tMs[i], group: res.group[i] });
  }
  return out;
}

export function ggMetrics(points: GGPoint[]): GGMetrics {
  const best = (score: (p: GGPoint) => number): Extreme | null => {
    let top: GGPoint | null = null, v = -Infinity;
    for (const p of points) { const s = score(p); if (s > v) { v = s; top = p; } }
    return top ? { value: v, i: top.i, gx: top.gx, gy: top.gy } : null;
  };
  const speeds = points.map((p) => p.speed).filter(Number.isFinite);
  return {
    samples: points.length,
    maxAccelG: best((p) => p.gx),
    maxBrakeG: best((p) => -p.gx),
    maxLeftG: best((p) => p.gy),
    maxRightG: best((p) => -p.gy),
    maxResultantG: best((p) => Math.hypot(p.gx, p.gy)),
    avgSpeedMps: speeds.length ? speeds.reduce((a, b) => a + b, 0) / speeds.length : null,
    maxSpeedMps: speeds.length ? speeds.reduce((m, v) => (v > m ? v : m), -Infinity) : null,
  };
}

export interface EnvelopePoint { angle: number; radius: number; gx: number; gy: number }

/** The performance envelope the car actually reached: for each direction (angle bin) the radius that `pct` of the samples in that direction stay under.
    Not a fitted circle or ellipse, so a car with a lopsided limit (more braking than acceleration, say) shows it.
    Directions with too little data are filled in between their neighbours, and the shape is smoothed lightly. Returns null if too few directions are covered. */
export function frictionEnvelope(points: GGPoint[], opts: { bins?: number; pct?: number; minPerBin?: number } = {}): EnvelopePoint[] | null {
  const bins = opts.bins ?? 36, pct = opts.pct ?? 0.97, minPerBin = opts.minPerBin ?? 4;
  const buckets: number[][] = Array.from({ length: bins }, () => []);
  for (const p of points) {
    const r = Math.hypot(p.gx, p.gy);
    if (r < 0.05) continue;
    const a = Math.atan2(p.gy, p.gx); // 0 = accelerating, pi/2 = left, pi = braking, -pi/2 = right
    const b = Math.min(bins - 1, Math.floor(((a + Math.PI) / (2 * Math.PI)) * bins));
    buckets[b].push(r);
  }
  const raw = buckets.map((v) => (v.length >= minPerBin ? percentile(v, pct) : NaN));
  const known = raw.filter(Number.isFinite).length;
  if (known < Math.max(6, bins / 4)) return null;
  const filled = raw.map((r, i) => {
    if (Number.isFinite(r)) return r;
    let lo = -1, hi = -1;
    for (let k = 1; k < bins; k++) { if (lo < 0 && Number.isFinite(raw[(i - k + bins) % bins])) lo = k; if (hi < 0 && Number.isFinite(raw[(i + k) % bins])) hi = k; if (lo >= 0 && hi >= 0) break; }
    const a = raw[(i - lo + bins) % bins], b = raw[(i + hi) % bins];
    return (a * hi + b * lo) / (lo + hi);
  });
  const smooth = filled.map((_, i) => 0.25 * filled[(i - 1 + bins) % bins] + 0.5 * filled[i] + 0.25 * filled[(i + 1) % bins]);
  return smooth.map((radius, i) => {
    const angle = -Math.PI + ((i + 0.5) / bins) * 2 * Math.PI;
    return { angle, radius, gx: radius * Math.cos(angle), gy: radius * Math.sin(angle) };
  });
}
