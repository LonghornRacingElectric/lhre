/* Timestamp-aware signal helpers. Telemetry is not sampled on a perfect grid, so nothing here assumes a fixed rate:
   segments are split at real gaps, filters use the actual step, and derivatives are local least-squares slopes in seconds. */

/** Index ranges [start, end) of runs of samples with finite time and no gap larger than `maxGapMs`. Time must be increasing within a run. */
export function segments(tMs: ArrayLike<number>, maxGapMs: number, ok?: (i: number) => boolean): [number, number][] {
  const out: [number, number][] = [];
  let start = -1;
  for (let i = 0; i < tMs.length; i++) {
    const good = Number.isFinite(tMs[i]) && (ok ? ok(i) : true);
    if (!good) {
      if (start >= 0) out.push([start, i]);
      start = -1;
      continue;
    }
    if (start < 0) { start = i; continue; }
    // a repeated or backwards timestamp, or a long gap, starts a new run
    if (!(tMs[i] > tMs[i - 1]) || tMs[i] - tMs[i - 1] > maxGapMs) {
      out.push([start, i]);
      start = i;
    }
  }
  if (start >= 0) out.push([start, tMs.length]);
  return out;
}

const ZERO_PHASE_RATIO = 0.6436; // -3 dB of two first-order passes sits at 0.6436 of the single-pass corner

/** Zero-phase low-pass: a first-order filter run forwards then backwards, with the real time step each sample.
    `cutoffHz` is the -3 dB frequency of the combined response. The input is one segment; NaN is not allowed inside it. */
export function lowpass(tMs: ArrayLike<number>, x: ArrayLike<number>, cutoffHz: number): number[] {
  const n = x.length;
  const y = Array.from(x);
  if (!(cutoffHz > 0) || n < 2) return y;
  const tau = 1 / (2 * Math.PI * (cutoffHz / ZERO_PHASE_RATIO));
  for (let i = 1; i < n; i++) {
    const a = 1 - Math.exp(-Math.max(0, (tMs[i] - tMs[i - 1]) / 1000) / tau);
    y[i] = y[i - 1] + a * (y[i] - y[i - 1]);
  }
  for (let i = n - 2; i >= 0; i--) {
    const a = 1 - Math.exp(-Math.max(0, (tMs[i + 1] - tMs[i]) / 1000) / tau);
    y[i] = y[i + 1] + a * (y[i] - y[i + 1]);
  }
  return y;
}

/** d x / d t in units per second: the slope of a straight line fitted to every sample within +-halfWindowSec of each point.
    Needs at least 3 samples in the window (2 at a segment edge is not enough), otherwise NaN. Works on uneven time steps. */
export function derivative(tMs: ArrayLike<number>, x: ArrayLike<number>, halfWindowSec: number): number[] {
  const n = x.length;
  const out = new Array<number>(n).fill(NaN);
  const hw = halfWindowSec * 1000;
  let lo = 0, hi = 0;
  for (let i = 0; i < n; i++) {
    while (tMs[lo] < tMs[i] - hw) lo++;
    if (hi < i) hi = i;
    while (hi + 1 < n && tMs[hi + 1] <= tMs[i] + hw) hi++;
    const m = hi - lo + 1;
    if (m < 3) continue;
    let st = 0, sx = 0;
    for (let k = lo; k <= hi; k++) { st += tMs[k]; sx += x[k]; }
    const mt = st / m, mx = sx / m;
    let num = 0, den = 0;
    for (let k = lo; k <= hi; k++) {
      const dt = (tMs[k] - mt) / 1000;
      num += dt * (x[k] - mx);
      den += dt * dt;
    }
    if (den > 0) out[i] = num / den;
  }
  return out;
}

/** Apply `fn` to each finite run of a series and write the results back; samples outside any run stay NaN. */
export function perSegment(segs: [number, number][], n: number, fn: (a: number, b: number) => number[]): number[] {
  const out = new Array<number>(n).fill(NaN);
  for (const [a, b] of segs) {
    const r = fn(a, b);
    for (let i = a; i < b; i++) out[i] = r[i - a];
  }
  return out;
}

/** Unwrap an angle series (radians) so it never jumps by 2 pi. */
export function unwrap(a: number[]): number[] {
  const out = a.slice();
  for (let i = 1; i < out.length; i++) {
    if (!Number.isFinite(out[i]) || !Number.isFinite(out[i - 1])) continue;
    let d = out[i] - out[i - 1];
    while (d > Math.PI) { out[i] -= 2 * Math.PI; d -= 2 * Math.PI; }
    while (d < -Math.PI) { out[i] += 2 * Math.PI; d += 2 * Math.PI; }
  }
  return out;
}

export const mean = (v: number[]): number => (v.length ? v.reduce((a, b) => a + b, 0) / v.length : NaN);

/** Percentile (0..1) of the finite values, linear between ranks. */
export function percentile(values: number[], p: number): number {
  const v = values.filter(Number.isFinite).sort((a, b) => a - b);
  if (!v.length) return NaN;
  const r = Math.max(0, Math.min(1, p)) * (v.length - 1);
  const lo = Math.floor(r), hi = Math.ceil(r);
  return v[lo] + (v[hi] - v[lo]) * (r - lo);
}
