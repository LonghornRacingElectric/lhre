/* Where the accelerometer points, and how the car is tilted.

   Mounting. The repository does not agree on which LocusLock axis is which (the enricher says gps_imu[0] is longitudinal, an older Grafana dashboard
   uses -gps_imu[2]), so the sensor-to-vehicle rotation is found from the data instead of assumed. While driving, the specific force the sensor
   reads, in sensor axes, is
       f = g_up * G  +  e_x * v_dot  +  e_y * (v * yaw_rate)  +  noise
   where e_x and e_y are the vehicle's forward and left axes and G is the gravity vector. v_dot comes from the speed and v * yaw_rate is the centripetal
   acceleration (both from the GPS path, no accelerometer needed). A least-squares fit of each sensor axis on [1, v_dot, v*yaw_rate] returns G, e_x and e_y
   directly. No standstill is needed, and the average of the accelerometer over a lap is never used as gravity (in the car's own axes that average is not
   zero: a lap that turns left a net 360 degrees has a lateral average of v * 2 pi / T).

   Tilt. Gravity has to be removed in the vehicle frame, so roll and pitch matter: 1 degree of roll leaks 0.017 g into the lateral axis. With
   up_v = third row of R(roll, pitch) = [-sin(pitch), sin(roll) cos(pitch), cos(roll) cos(pitch)], the specific force is f = a + g * up_v. */

import { cross, dot, mountFromAxes, norm, unit, type Mat3, type Vec3 } from "./vec";
import { derivative, segments, perSegment, lowpass } from "./signal";

export interface MountEstimate {
  ok: boolean;
  /** Rows are the vehicle axes in sensor coordinates: vehicle = R * sensor. Identity when not ok. */
  R: Mat3;
  /** What the fit found, in sensor axes (null when there was not enough data). */
  gravity: Vec3 | null;
  forward: Vec3 | null;
  left: Vec3 | null;
  /** Fit quality. gravityNorm should be near 9.81; forwardGain and leftGain near 1 (a little low is normal: the GPS-derived inputs are noisy). */
  quality: { samples: number; gravityNorm: number; forwardGain: number; leftGain: number; handednessOk: boolean };
  notes: string[];
}

export interface MountInput {
  tMs: number[];
  accel: [number[], number[], number[]];
  speed: number[];
  yawRate: number[];
}

const EMPTY: MountEstimate = {
  ok: false,
  R: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
  gravity: null, forward: null, left: null,
  quality: { samples: 0, gravityNorm: NaN, forwardGain: NaN, leftGain: NaN, handednessOk: false },
  notes: [],
};

/** Solve the 3x3 system A x = b by Cramer's rule. Returns null if it is singular. */
function solve3(A: number[][], b: number[]): Vec3 | null {
  const det = (m: number[][]) => m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0]) + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]);
  const d = det(A);
  if (!Number.isFinite(d) || Math.abs(d) < 1e-9) return null;
  const col = (k: number) => A.map((row, i) => row.map((v, j) => (j === k ? b[i] : v)));
  return [det(col(0)) / d, det(col(1)) / d, det(col(2)) / d];
}

/** Finds the sensor-to-vehicle rotation. With `leverArm` (sensor minus CG, vehicle axes) the planar rotation terms alpha x r and omega x (omega x r)
    are taken out of the readings and the fit is repeated once, so the offset of the sensor does not bias the axes. */
export function estimateMounting(inp: MountInput, opts: { maxGapMs: number; minSpeed?: number; leverArm?: Vec3 }): MountEstimate {
  const first = fitMounting(inp, opts);
  if (!first.ok || !opts.leverArm) return first;
  const { tMs, accel, yawRate } = inp;
  const n = tMs.length;
  const segs = segments(tMs, opts.maxGapMs, (i) => Number.isFinite(yawRate[i]));
  const alpha = perSegment(segs, n, (a, b) => derivative(tMs.slice(a, b), lowpass(tMs.slice(a, b), yawRate.slice(a, b), 2), 0.4));
  let est = first;
  for (let pass = 0; pass < 2; pass++) {
    const Rt: Mat3 = [[est.R[0][0], est.R[1][0], est.R[2][0]], [est.R[0][1], est.R[1][1], est.R[2][1]], [est.R[0][2], est.R[1][2], est.R[2][2]]];
    const adj: [number[], number[], number[]] = [accel[0].slice(), accel[1].slice(), accel[2].slice()];
    for (let i = 0; i < n; i++) {
      if (!Number.isFinite(yawRate[i]) || !Number.isFinite(alpha[i])) continue;
      const w: Vec3 = [0, 0, yawRate[i]], al: Vec3 = [0, 0, alpha[i]];
      const corr = cross(al, opts.leverArm).map((v, k) => v + cross(w, cross(w, opts.leverArm!))[k]) as Vec3;
      const cs: Vec3 = [dot(Rt[0], corr), dot(Rt[1], corr), dot(Rt[2], corr)];
      adj[0][i] -= cs[0]; adj[1][i] -= cs[1]; adj[2][i] -= cs[2];
    }
    const next = fitMounting({ ...inp, accel: adj }, opts);
    if (!next.ok) break;
    est = next;
  }
  return est;
}

function fitMounting(inp: MountInput, opts: { maxGapMs: number; minSpeed?: number }): MountEstimate {
  const { tMs, accel, speed, yawRate } = inp;
  const minSpeed = opts.minSpeed ?? 2;
  const n = tMs.length;
  const segs = segments(tMs, opts.maxGapMs, (i) => Number.isFinite(speed[i]) && Number.isFinite(yawRate[i]) && Number.isFinite(accel[0][i]) && Number.isFinite(accel[1][i]) && Number.isFinite(accel[2][i]));
  // v_dot from the speed, smoothed a little: GPS speed steps are coarse.
  const vdot = perSegment(segs, n, (a, b) => {
    const t = tMs.slice(a, b), v = lowpass(t, speed.slice(a, b), 1.5);
    return derivative(t, v, 0.4);
  });
  const rows: { one: number; x1: number; x2: number; f: Vec3 }[] = [];
  for (let i = 0; i < n; i++) {
    if (!(speed[i] > minSpeed) || !Number.isFinite(vdot[i])) continue;
    rows.push({ one: 1, x1: vdot[i], x2: speed[i] * yawRate[i], f: [accel[0][i], accel[1][i], accel[2][i]] });
  }
  if (rows.length < 30) return { ...EMPTY, notes: ["Not enough moving samples with speed and yaw rate to find the sensor orientation (" + rows.length + ")."] };

  // normal equations for [1, x1, x2]
  const S = [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
  const T: Vec3[] = [[0, 0, 0], [0, 0, 0], [0, 0, 0]]; // T[basis][axis]
  for (const r of rows) {
    const phi = [r.one, r.x1, r.x2];
    for (let p = 0; p < 3; p++) {
      for (let q = 0; q < 3; q++) S[p][q] += phi[p] * phi[q];
      for (let k = 0; k < 3; k++) T[p][k] += phi[p] * r.f[k];
    }
  }
  const coef: Vec3[] = [[0, 0, 0], [0, 0, 0], [0, 0, 0]]; // coef[basis] = vector in sensor axes
  for (let k = 0; k < 3; k++) {
    const sol = solve3(S, [T[0][k], T[1][k], T[2][k]]);
    if (!sol) return { ...EMPTY, notes: ["The orientation fit was degenerate: the drive has no variation in acceleration or turning."] };
    for (let p = 0; p < 3; p++) coef[p][k] = sol[p];
  }
  const [gravity, forward, left] = coef;
  const R = mountFromAxes(gravity, forward);
  if (!R) return { ...EMPTY, notes: ["The fitted gravity and forward axes are parallel; cannot build a rotation."] };
  const handednessOk = dot(R[1], left) > 0; // the measured left axis agrees with Z x X
  const notes: string[] = [];
  const gN = norm(gravity), fG = norm(forward), lG = norm(left);
  if (Math.abs(gN - 9.80665) > 1.2) notes.push("Fitted gravity is " + gN.toFixed(2) + " m/s2, not 9.81: the accelerometer scale or offset is off.");
  if (!handednessOk) notes.push("The fitted left axis points the wrong way for a right-handed frame: check the yaw sign (GPS path or gyro) before trusting the lateral sign.");
  if (fG < 0.4 || lG < 0.4) notes.push("The fit found little acceleration along the forward or lateral axis; the drive may be too steady to fix the orientation.");
  return { ok: true, R, gravity, forward, left, quality: { samples: rows.length, gravityNorm: gN, forwardGain: fG, leftGain: lG, handednessOk }, notes };
}

export interface AttitudeInput {
  tMs: number[];
  /** Specific force in the vehicle frame (gravity included), m/s2. */
  f: [number[], number[], number[]];
  /** Angular rate in the vehicle frame, rad/s, or null when there is no gyro. */
  omega: [number[], number[], number[]] | null;
  speed: number[];
  /** Yaw rate used for the centripetal term of the tilt estimate (gyro Z if there is a gyro, else from the GPS path). */
  yawRate: number[];
}

/** Roll and pitch (radians) per sample, one segment at a time. Positive roll lifts the left side (right-handed rotation about +X); positive pitch lowers the nose (about +Y). */
export function estimateAttitude(inp: AttitudeInput, mode: "level" | "kinematic" | "complementary", tauSec: number, maxGapMs: number, g0: number): { roll: number[]; pitch: number[] } {
  const n = inp.tMs.length;
  const roll = new Array<number>(n).fill(0), pitch = new Array<number>(n).fill(0);
  if (mode === "level") return { roll, pitch };
  const segs = segments(inp.tMs, maxGapMs, (i) => Number.isFinite(inp.f[0][i]) && Number.isFinite(inp.f[1][i]) && Number.isFinite(inp.f[2][i]));
  for (const [a, b] of segs) {
    const t = inp.tMs.slice(a, b);
    const speed = inp.speed.slice(a, b).map((v) => (Number.isFinite(v) ? v : 0));
    const yaw = inp.yawRate.slice(a, b).map((v) => (Number.isFinite(v) ? v : 0));
    const vdot = derivative(t, lowpass(t, speed, 1.5), 0.4).map((v) => (Number.isFinite(v) ? v : 0));
    // kinematic tilt: the part of f that is not the car's own planar acceleration is gravity
    // Subtract the car's own planar acceleration first, then smooth the remainder, so the two signals are filtered together and cancel cleanly.
    const fx = lowpass(t, inp.f[0].slice(a, b).map((v, i) => v - vdot[i]), 0.4);
    const fy = lowpass(t, inp.f[1].slice(a, b).map((v, i) => v - speed[i] * yaw[i]), 0.4);
    const clamp = (v: number) => Math.max(-0.5, Math.min(0.5, v));
    const pm = fx.map((v) => Math.asin(clamp(-v / g0)));
    const rm = fy.map((v, i) => Math.asin(clamp(v / g0 / Math.cos(pm[i]))));
    let ph = rm[0], th = pm[0];
    for (let i = 0; i < t.length; i++) {
      if (i > 0 && mode === "complementary" && inp.omega) {
        const dt = (t[i] - t[i - 1]) / 1000;
        const wx = inp.omega[0][a + i], wy = inp.omega[1][a + i], wz = inp.omega[2][a + i];
        if ([wx, wy, wz].every(Number.isFinite)) {
          const dph = wx + (wy * Math.sin(ph) + wz * Math.cos(ph)) * Math.tan(th);
          const dth = wy * Math.cos(ph) - wz * Math.sin(ph);
          ph += dph * dt; th += dth * dt;
          const k = 1 - Math.exp(-dt / Math.max(0.05, tauSec));
          ph += k * (rm[i] - ph); th += k * (pm[i] - th);
        } else { ph = rm[i]; th = pm[i]; }
      } else {
        ph = rm[i]; th = pm[i];
      }
      roll[a + i] = ph; pitch[a + i] = th;
    }
  }
  return { roll, pitch };
}

/** The unit "up" direction in the vehicle frame for a roll and pitch. */
export const upInVehicle = (roll: number, pitch: number): Vec3 => [-Math.sin(pitch), Math.sin(roll) * Math.cos(pitch), Math.cos(roll) * Math.cos(pitch)];

export { cross, unit };
