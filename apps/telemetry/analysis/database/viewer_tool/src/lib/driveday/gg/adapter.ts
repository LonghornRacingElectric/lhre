/* Turns LAPDOG laps (positions plus the inertial channels in lap.imu) into the plain arrays the physics wants. */

import { GYRO_CORNERS, type LapImu } from "./channels";
import { derivative, lowpass, perSegment, segments, unwrap } from "./signal";
import type { GGInput } from "./physics";
import type { PathInput } from "./path";

/** What the adapter needs from a lap. LAPDOG's Lap satisfies this. */
export interface GGLapLike {
  t0: number;
  kind?: string;
  imu?: LapImu;
  ch: { t: number[] };
  /** x, y in metres (east, north), speed in m/s. */
  pts: ArrayLike<ArrayLike<number>>;
}

/** Yaw rate (rad/s, positive counter-clockwise) from the path itself: the heading of the GPS track and its rate of change.
    GPS heading is only meaningful while moving, so slow samples are NaN. */
export function yawRateFromPath(tMs: number[], x: number[], y: number[], speed: number[], maxGapMs: number): number[] {
  const n = tMs.length;
  const segs = segments(tMs, maxGapMs, (i) => Number.isFinite(x[i]) && Number.isFinite(y[i]));
  const out = new Array<number>(n).fill(NaN);
  for (const [a, b] of segs) {
    if (b - a < 5) continue;
    const t = tMs.slice(a, b);
    const dx = derivative(t, lowpass(t, x.slice(a, b), 2), 0.4), dy = derivative(t, lowpass(t, y.slice(a, b), 2), 0.4);
    const moving = dx.map((v, i) => Number.isFinite(v) && Number.isFinite(dy[i]) && Math.hypot(v, dy[i]) > 1);
    const sub = segments(t, maxGapMs, (i) => moving[i]);
    const r = perSegment(sub, t.length, (p, q) => {
      const h = unwrap(Array.from({ length: q - p }, (_, k) => Math.atan2(dy[p + k], dx[p + k])));
      return derivative(t.slice(p, q), h, 0.4);
    });
    for (let i = a; i < b; i++) out[i] = r[i - a];
  }
  for (let i = 0; i < n; i++) if (!(speed[i] > 0.5)) out[i] = NaN;
  return out;
}

/** Mean of the corner gyros per axis. All four are the same rigid body, so they measure the same angular velocity once they share axes.
    Until each corner's mounting is measured they are assumed to share the gyro mounting in the config. */
function meanGyro(imu: LapImu, n: number): [number[], number[], number[]] | undefined {
  const axes = (["x", "y", "z"] as const).map((a) => {
    const cols = GYRO_CORNERS.map((c) => imu.ch[`gyro_${c}_${a}` as const]).filter((v): v is number[] => !!v);
    if (!cols.length) return null;
    return Array.from({ length: n }, (_, i) => {
      const v = cols.map((c) => c[i]).filter(Number.isFinite);
      return v.length ? v.reduce((p, q) => p + q, 0) / v.length : NaN;
    });
  });
  return axes.every(Boolean) ? (axes as [number[], number[], number[]]) : undefined;
}

export interface LapGGInput extends GGInput {
  /** Which laps (indices into the array passed in) the samples came from; same as `group`. */
  laps: number[];
}

/** One continuous input for several laps. Timestamps are absolute (lap start + offset), so the pipeline's gap handling keeps laps apart. */
export function lapsToGGInput(laps: GGLapLike[], maxGapMs = 400): LapGGInput | null {
  const tMs: number[] = [], ax: number[] = [], ay: number[] = [], az: number[] = [];
  const gx: number[] = [], gy: number[] = [], gz: number[] = [];
  const speed: number[] = [], yaw: number[] = [], group: number[] = [];
  let anyGyro = false;
  const used: number[] = [];
  laps.forEach((lap, li) => {
    const imu = lap.imu;
    if (!imu) return;
    const n = imu.t.length;
    if (n < 3 || n !== lap.pts.length) return;
    const t = imu.t.map((v) => lap.t0 + v);
    const x = Array.from({ length: n }, (_, i) => lap.pts[i][0]);
    const y = Array.from({ length: n }, (_, i) => lap.pts[i][1]);
    const v = Array.from({ length: n }, (_, i) => lap.pts[i][2]);
    const gyro = meanGyro(imu, n);
    if (gyro) anyGyro = true;
    const yr = yawRateFromPath(t, x, y, v, maxGapMs);
    for (let i = 0; i < n; i++) {
      tMs.push(t[i]); ax.push(imu.ch.imu_ax![i]); ay.push(imu.ch.imu_ay![i]); az.push(imu.ch.imu_az![i]);
      gx.push(gyro ? gyro[0][i] : NaN); gy.push(gyro ? gyro[1][i] : NaN); gz.push(gyro ? gyro[2][i] : NaN);
      speed.push(v[i]); yaw.push(yr[i]); group.push(li);
    }
    used.push(li);
  });
  if (!tMs.length) return null;
  return { tMs, accel: [ax, ay, az], gyro: anyGyro ? [gx, gy, gz] : undefined, speed, yawRateGps: yaw, group, laps: used };
}

/** The same laps as a GPS track only: positions (and nothing else) joined in time order with a lap index per sample. Works without any inertial data. */
export function lapsToPathInput(laps: Pick<GGLapLike, "t0" | "ch" | "pts">[]): (PathInput & { group: number[] }) | null {
  const tMs: number[] = [], x: number[] = [], y: number[] = [], group: number[] = [];
  laps.forEach((lap, li) => {
    const n = lap.ch.t.length;
    if (n < 7 || n !== lap.pts.length) return;
    for (let i = 0; i < n; i++) { tMs.push(lap.t0 + lap.ch.t[i]); x.push(lap.pts[i][0]); y.push(lap.pts[i][1]); group.push(li); }
  });
  return tMs.length ? { tMs, x, y, group } : null;
}
