/* GG from the GPS track alone: no accelerometer, no gyro.

   The GPS antenna rides on the LocusLock, so the track is the path of that point, not of the CG. A rigid car turning moves the two differently, and
   the difference is exactly the lever-arm term (alpha x r + omega x (omega x r)). Here it is applied in position space, which is the same physics:
     1. heading psi of the car (first taken from the antenna's own track)
     2. CG track  p_cg = p_antenna - Rz(psi) * r_xy        (r is the CG-to-sensor lever arm, vehicle axes)
     3. velocity and acceleration of the CG by local straight-line fits on the lightly low-passed track
     4. psi again from the CG's velocity direction, and repeat a few times
     5. world acceleration of the CG rotated into the car's axes: ax along psi, ay to its left.
   No gravity enters (the track is horizontal) and no mounting rotation is needed, which are the weak points of the accelerometer route.

   What it cannot do: the car is assumed to point along its velocity (no side slip), so at the limit, where a car may slide several degrees, some lateral
   acceleration leaks into the longitudinal axis (about sin(slip angle) of the lateral G). It also has no roll or pitch, and GPS at 10 Hz is coarse.
   Heights are ignored: only the horizontal part of r is used. Treat it as a good estimate of the CG's path acceleration, not a measurement of forces on the car. */

import { DEFAULT_GG_CONFIG, STANDARD_GRAVITY, leverArm, type GGConfig } from "./config";
import { derivative, lowpass, segments, unwrap } from "./signal";
import type { GGResult } from "./physics";

export interface PathInput {
  tMs: number[];
  /** Metres east and north of any origin. NaN marks a missing fix. */
  x: number[];
  y: number[];
  group?: number[];
}

const nanArray = (n: number) => new Array<number>(n).fill(NaN);

/** Heading of a velocity vector with the previous value held through slow stretches, where direction is meaningless. */
function headingOf(vx: number[], vy: number[], minSpeed: number): number[] {
  const raw = vx.map((v, i) => (Math.hypot(v, vy[i]) > minSpeed ? Math.atan2(vy[i], v) : NaN));
  let last = NaN;
  for (let i = 0; i < raw.length; i++) { if (Number.isFinite(raw[i])) last = raw[i]; else raw[i] = last; }
  let next = NaN;
  for (let i = raw.length - 1; i >= 0; i--) { if (Number.isFinite(raw[i])) next = raw[i]; else raw[i] = next; }
  return unwrap(raw);
}

export function computeGGFromPath(inp: PathInput, cfg: GGConfig = DEFAULT_GG_CONFIG, gpsCutoffHz = 2): GGResult {
  const n = inp.tMs.length;
  const g0 = STANDARD_GRAVITY;
  const r = leverArm(cfg);
  const group = inp.group && inp.group.length === n ? inp.group : new Array<number>(n).fill(0);
  const segs = segments(inp.tMs, cfg.filter.maxGapMs, (i) => Number.isFinite(inp.x[i]) && Number.isFinite(inp.y[i])).filter(([a, b]) => b - a >= 7);
  const hw = Math.max(0.2, cfg.filter.derivativeHalfWindowSec);

  const gx = nanArray(n), gy = nanArray(n), gxRaw = nanArray(n), gyRaw = nanArray(n), speed = nanArray(n), correction = nanArray(n);
  const yaw = nanArray(n), yawAcc = nanArray(n);
  const valid = new Array<boolean>(n).fill(false);
  let droppedSpeed = 0, droppedGlitch = 0;

  const analyse = (t: number[], x: number[], y: number[]) => {
    const lp = (v: number[]) => (gpsCutoffHz > 0 ? lowpass(t, v, gpsCutoffHz) : v);
    const kin = (px: number[], py: number[]) => {
      const vx = derivative(t, lp(px), hw), vy = derivative(t, lp(py), hw);
      return { vx, vy, ax: derivative(t, vx.map((v) => (Number.isFinite(v) ? v : 0)), hw), ay: derivative(t, vy.map((v) => (Number.isFinite(v) ? v : 0)), hw) };
    };
    const ant = kin(x, y);
    let psi = headingOf(ant.vx, ant.vy, 0.5);
    let cg = ant;
    for (let it = 0; it < 3; it++) {
      const cx = x.map((v, i) => v - (r[0] * Math.cos(psi[i]) - r[1] * Math.sin(psi[i])));
      const cy = y.map((v, i) => v - (r[0] * Math.sin(psi[i]) + r[1] * Math.cos(psi[i])));
      cg = kin(cx, cy);
      psi = headingOf(cg.vx, cg.vy, 0.5);
    }
    return { ant, cg, psi };
  };

  for (const [a, b] of segs) {
    const t = inp.tMs.slice(a, b), x = inp.x.slice(a, b), y = inp.y.slice(a, b);
    const { ant, cg, psi } = analyse(t, x, y);
    const psiAnt = headingOf(ant.vx, ant.vy, 0.5);
    const w = derivative(t, lowpass(t, psi, 3), hw);
    const al = derivative(t, w.map((v) => (Number.isFinite(v) ? v : 0)), hw);
    for (let k = 0; k < t.length; k++) {
      const i = a + k;
      // path-frame acceleration of the CG: along the car's heading, and to its left
      const c = Math.cos(psi[k]), s = Math.sin(psi[k]);
      const axC = cg.ax[k] * c + cg.ay[k] * s, ayC = -cg.ax[k] * s + cg.ay[k] * c;
      // the antenna's own track, in the antenna's own heading (what you get without the correction)
      const ca = Math.cos(psiAnt[k]), sa = Math.sin(psiAnt[k]);
      const axA = ant.ax[k] * ca + ant.ay[k] * sa, ayA = -ant.ax[k] * sa + ant.ay[k] * ca;
      speed[i] = Math.hypot(cg.vx[k], cg.vy[k]);
      yaw[i] = w[k]; yawAcc[i] = al[k];
      if (![axC, ayC, axA, ayA].every(Number.isFinite)) continue;
      gx[i] = axC / g0; gy[i] = ayC / g0; gxRaw[i] = axA / g0; gyRaw[i] = ayA / g0;
      correction[i] = Math.hypot(axA - axC, ayA - ayC);
      if (!(speed[i] >= cfg.validity.minSpeedMps)) { droppedSpeed++; continue; }
      if (Math.hypot(gx[i], gy[i]) > cfg.validity.maxPlausibleG) { droppedGlitch++; continue; }
      valid[i] = true;
    }
  }
  const covered = new Array<boolean>(n).fill(false);
  for (const [a, b] of segs) for (let i = a; i < b; i++) covered[i] = true;
  const droppedMissing = inp.x.reduce((k, v, i) => k + (Number.isFinite(v) && Number.isFinite(inp.y[i]) && Number.isFinite(inp.tMs[i]) ? 0 : 1), 0);
  const droppedGap = covered.reduce((k, c, i) => k + (!c && Number.isFinite(inp.x[i]) && Number.isFinite(inp.y[i]) ? 1 : 0), 0);
  const validCount = valid.reduce((k, v) => k + (v ? 1 : 0), 0);
  const zeros = nanArray(n);

  return {
    n, tMs: inp.tMs, gx, gy, gz: zeros, gxRaw, gyRaw,
    omega: [zeros, zeros, yaw], alpha: [zeros, zeros, yawAcc], roll: zeros.map(() => 0), pitch: zeros.map(() => 0),
    speed, group, valid, correction,
    mount: { ok: false, R: [[1, 0, 0], [0, 1, 0], [0, 0, 1]], gravity: null, forward: null, left: null, quality: { samples: 0, gravityNorm: NaN, forwardGain: NaN, leftGain: NaN, handednessOk: true }, notes: [] },
    notes: [
      "GPS only: acceleration comes from the track of the LocusLock antenna, moved to the CG by the lever arm in position space. No accelerometer or gyro was used.",
      "The car is assumed to point along its velocity (no side slip). At the limit a car slides a few degrees, which moves a little lateral G into the longitudinal axis.",
      "No roll or pitch, and only the horizontal part of the lever arm is used. GPS is coarse: expect smoother, lower peaks than an accelerometer.",
      ...(validCount ? [] : ["No valid samples were produced from the track."]),
    ],
    stats: { samples: n, valid: validCount, droppedGap, droppedSpeed, droppedGlitch, droppedMissing },
    config: cfg,
  };
}


/** GG straight from the longitudinal and lateral G channels LAPDOG already derives from the GPS track (lap.ch.gacc, lap.ch.glat).
    These are at the antenna, with no lever-arm correction, so the "CG" and "sensor" views are the same numbers. */
export interface ChannelLap { t0: number; ch: { t: number[]; gacc: number[]; glat: number[] }; pts: ArrayLike<ArrayLike<number>> }

export function ggFromChannels(laps: ChannelLap[], cfg: GGConfig = DEFAULT_GG_CONFIG): GGResult {
  const tMs: number[] = [], gx: number[] = [], gy: number[] = [], speed: number[] = [], group: number[] = [];
  laps.forEach((lap, li) => {
    const n = lap.ch.t.length;
    if (n !== lap.pts.length) return;
    for (let i = 0; i < n; i++) { tMs.push(lap.t0 + lap.ch.t[i]); gx.push(lap.ch.gacc[i]); gy.push(lap.ch.glat[i]); speed.push(lap.pts[i][2]); group.push(li); }
  });
  const n = tMs.length;
  const valid = tMs.map((_, i) => Number.isFinite(gx[i]) && Number.isFinite(gy[i]) && speed[i] >= cfg.validity.minSpeedMps && Math.hypot(gx[i], gy[i]) <= cfg.validity.maxPlausibleG);
  const zeros = nanArray(n).fill(0);
  const validCount = valid.reduce((k, v) => k + (v ? 1 : 0), 0);
  return {
    n, tMs, gx, gy, gz: zeros, gxRaw: gx, gyRaw: gy,
    omega: [zeros, zeros, zeros], alpha: [zeros, zeros, zeros], roll: zeros, pitch: zeros,
    speed, group, valid, correction: zeros,
    mount: { ok: false, R: [[1, 0, 0], [0, 1, 0], [0, 0, 1]], gravity: null, forward: null, left: null, quality: { samples: 0, gravityNorm: NaN, forwardGain: NaN, leftGain: NaN, handednessOk: true }, notes: [] },
    notes: [
      "GPS G channels: the longitudinal and lateral G LAPDOG already derives from the GPS track, plotted as they are.",
      "They are at the GPS antenna, not the CG: no lever-arm correction is applied, so the CG and sensor views are identical.",
      "Lateral G comes from path curvature, so it assumes no side slip. No accelerometer was used.",
    ],
    stats: { samples: n, valid: validCount, droppedGap: 0, droppedSpeed: 0, droppedGlitch: 0, droppedMissing: n - validCount },
    config: cfg,
  };
}
