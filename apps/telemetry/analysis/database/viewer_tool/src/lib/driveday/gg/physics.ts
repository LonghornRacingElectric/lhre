/* The GG pipeline: raw LocusLock accelerometer (and gyro) in, acceleration at the CG out.

   1. validate timestamps, split at gaps, drop non-finite samples
   2. sensor -> vehicle frame (calibration, then the mounting rotation)
   3. angular velocity into the vehicle frame, filtered
   4. angular acceleration alpha = d(omega)/dt (local straight-line fit, uneven time steps)
   5. attitude (roll, pitch) and gravity removal:  a_sensor = f - g * up_v
   6. rigid-body transfer to the CG:   a_CG = a_sensor - alpha x r - omega x (omega x r)
        r = (sensor position) - (CG position), in vehicle axes
        alpha x r is the tangential term, omega x (omega x r) the centripetal term; all three rotation axes are used
   7. G = a / 9.80665; keep valid samples; metrics

   Sign convention of the output: Gx positive = accelerating (forward), Gy positive = to the LEFT; Gz positive = up. */

import { DEFAULT_GG_CONFIG, STANDARD_GRAVITY, leverArm, type GGConfig } from "./config";
import { estimateAttitude, estimateMounting, upInVehicle, type MountEstimate } from "./orientation";
import { derivative, lowpass, perSegment, segments } from "./signal";
import { cross, matFromQuat, mulMat, sub, type Mat3, type Vec3 } from "./vec";

export interface GGInput {
  /** Timestamps in ms, any origin. */
  tMs: number[];
  /** Accelerometer in the sensor's own axes, m/s2, gravity included unless config.accelIncludesGravity is false. NaN marks a missing value. */
  accel: [number[], number[], number[]];
  /** Gyro in the gyro unit's own axes, rad/s. Omit when the log has none. */
  gyro?: [number[], number[], number[]];
  /** Speed over ground, m/s. */
  speed?: number[];
  /** Yaw rate (rad/s, positive counter-clockwise) from the GPS path. Used to find the sensor orientation, and in place of a gyro for the yaw term when there is no gyro. */
  yawRateGps?: number[];
  /** Any label you want carried through per sample (lap index, say). */
  group?: number[];
}

export interface GGResult {
  n: number;
  tMs: number[];
  /** G at the CG, vehicle axes. NaN where the sample is not valid. */
  gx: number[];
  gy: number[];
  gz: number[];
  /** G at the sensor with gravity removed but NO lever-arm correction: what a plot of the raw channels would show. */
  gxRaw: number[];
  gyRaw: number[];
  /** Vehicle-frame rotation of the car, rad/s and rad/s2 (NaN without a gyro or yaw rate). */
  omega: [number[], number[], number[]];
  alpha: [number[], number[], number[]];
  roll: number[];
  pitch: number[];
  speed: number[];
  group: number[];
  valid: boolean[];
  /** How far the lever-arm term moved the answer, m/s2 (|a_sensor - a_CG| in the horizontal plane). */
  correction: number[];
  mount: MountEstimate;
  /** What was applied and what was not. Show these to the user. */
  notes: string[];
  stats: { samples: number; valid: number; droppedGap: number; droppedSpeed: number; droppedGlitch: number; droppedMissing: number };
  config: GGConfig;
}

const nanArray = (n: number) => new Array<number>(n).fill(NaN);

/** Rigid-body transfer of a sensor acceleration to the CG. All vectors in the same (vehicle) frame, SI units.
    a_sensor = a_CG + alpha x r + omega x (omega x r)  =>  a_CG = a_sensor - alpha x r - omega x (omega x r). */
export function transferToCg(aSensor: Vec3, omega: Vec3, alpha: Vec3, r: Vec3): Vec3 {
  const tangential = cross(alpha, r);
  const centripetal = cross(omega, cross(omega, r));
  return sub(sub(aSensor, tangential), centripetal);
}

export function computeGG(inp: GGInput, cfgIn: GGConfig = DEFAULT_GG_CONFIG): GGResult {
  const cfg = cfgIn;
  const n = inp.tMs.length;
  const g0 = STANDARD_GRAVITY;
  const r = leverArm(cfg);
  const notes: string[] = [];
  const speed = inp.speed && inp.speed.length === n ? inp.speed : nanArray(n);
  const group = inp.group && inp.group.length === n ? inp.group : new Array<number>(n).fill(0);

  /* 1. validity and segments */
  const present = (i: number) => Number.isFinite(inp.tMs[i]) && Number.isFinite(inp.accel[0][i]) && Number.isFinite(inp.accel[1][i]) && Number.isFinite(inp.accel[2][i]);
  const segs = segments(inp.tMs, cfg.filter.maxGapMs, present);
  const inSeg = new Array<boolean>(n).fill(false);
  for (const [a, b] of segs) for (let i = a; i < b; i++) inSeg[i] = true;
  let droppedMissing = 0, droppedGap = 0;
  for (let i = 0; i < n; i++) if (!present(i)) droppedMissing++; else if (!inSeg[i]) droppedGap++;
  // runs of fewer than 3 samples cannot be differentiated; leave them out rather than guess
  const usable = segs.filter(([a, b]) => b - a >= 3);
  const usableMask = new Array<boolean>(n).fill(false);
  for (const [a, b] of usable) for (let i = a; i < b; i++) usableMask[i] = true;
  droppedGap += segs.reduce((k, [a, b]) => k + (b - a < 3 ? b - a : 0), 0);

  /* 2. calibration, then the mounting rotation */
  const calibrated: [number[], number[], number[]] = [nanArray(n), nanArray(n), nanArray(n)];
  for (let i = 0; i < n; i++) {
    if (!usableMask[i]) continue;
    for (let k = 0; k < 3; k++) calibrated[k][i] = (inp.accel[k][i] - cfg.accelCal.bias[k]) * cfg.accelCal.scale[k];
  }
  const haveGyro = !!inp.gyro && inp.gyro.every((c) => c.length === n && c.some(Number.isFinite));
  const yawGps = inp.yawRateGps && inp.yawRateGps.length === n ? inp.yawRateGps : null;

  let mount: MountEstimate;
  let R: Mat3;
  if (cfg.mount.mode === "manual") {
    R = matFromQuat(cfg.mount.quat);
    mount = { ok: true, R, gravity: null, forward: null, left: null, quality: { samples: 0, gravityNorm: NaN, forwardGain: NaN, leftGain: NaN, handednessOk: true }, notes: ["Using the manual mounting rotation from the configuration."] };
  } else if (yawGps && inp.speed) {
    mount = estimateMounting({ tMs: inp.tMs, accel: calibrated, speed, yawRate: yawGps }, { maxGapMs: cfg.filter.maxGapMs, leverArm: r });
    R = mount.R;
    if (!mount.ok) notes.push(...mount.notes, "Falling back to the configured mounting rotation (identity unless you changed it).");
    if (!mount.ok) R = matFromQuat(cfg.mount.quat);
  } else {
    R = matFromQuat(cfg.mount.quat);
    mount = { ...mountPlaceholder(R), notes: ["No speed and GPS yaw rate, so the sensor orientation cannot be detected. Using the configured rotation."] };
    notes.push(...mount.notes);
  }
  notes.push(...(mount.ok ? mount.notes : []));

  const f: [number[], number[], number[]] = [nanArray(n), nanArray(n), nanArray(n)];
  for (let i = 0; i < n; i++) {
    if (!usableMask[i]) continue;
    const v = mulMat(R, [calibrated[0][i], calibrated[1][i], calibrated[2][i]]);
    f[0][i] = v[0]; f[1][i] = v[1]; f[2][i] = v[2];
  }
  if (cfg.filter.accelCutoffHz > 0) {
    for (let k = 0; k < 3; k++) {
      const filtered = perSegment(usable, n, (a, b) => lowpass(inp.tMs.slice(a, b), f[k].slice(a, b), cfg.filter.accelCutoffHz));
      for (let i = 0; i < n; i++) if (usableMask[i]) f[k][i] = filtered[i];
    }
  }

  /* 3. angular velocity in the vehicle frame */
  const omega: [number[], number[], number[]] = [nanArray(n), nanArray(n), nanArray(n)];
  let rotationNote: string;
  if (haveGyro) {
    const Rg = matFromQuat(cfg.gyroMount.quat);
    for (let i = 0; i < n; i++) {
      if (!usableMask[i]) continue;
      const w = mulMat(Rg, [inp.gyro![0][i] - cfg.gyroCal.bias[0], inp.gyro![1][i] - cfg.gyroCal.bias[1], inp.gyro![2][i] - cfg.gyroCal.bias[2]]);
      omega[0][i] = w[0]; omega[1][i] = w[1]; omega[2][i] = w[2];
    }
    if (cfg.filter.gyroCutoffHz > 0) {
      for (let k = 0; k < 3; k++) {
        // a gyro sample can be missing inside an accelerometer segment: filter only its own finite runs
        const gs = segments(inp.tMs, cfg.filter.maxGapMs, (i) => usableMask[i] && Number.isFinite(omega[k][i]));
        const filtered = perSegment(gs, n, (a, b) => lowpass(inp.tMs.slice(a, b), omega[k].slice(a, b), cfg.filter.gyroCutoffHz));
        for (let i = 0; i < n; i++) omega[k][i] = filtered[i];
      }
    }
    rotationNote = "Full 3D rotation (roll, pitch and yaw rates and accelerations) from the gyro.";
  } else if (yawGps) {
    for (let i = 0; i < n; i++) if (usableMask[i] && Number.isFinite(yawGps[i])) { omega[0][i] = 0; omega[1][i] = 0; omega[2][i] = yawGps[i]; }
    rotationNote = "No gyro: yaw rate comes from the GPS path and roll and pitch rates are taken as zero, so the roll and pitch parts of the lever-arm correction are missing. Yaw dominates in cornering, but this is less accurate.";
  } else {
    for (let i = 0; i < n; i++) if (usableMask[i]) { omega[0][i] = 0; omega[1][i] = 0; omega[2][i] = 0; }
    rotationNote = "No gyro and no GPS yaw rate: the lever-arm correction could not be applied, so these values are at the sensor, not the CG.";
  }
  notes.push(rotationNote);

  /* 4. angular acceleration */
  const alpha: [number[], number[], number[]] = [nanArray(n), nanArray(n), nanArray(n)];
  for (let k = 0; k < 3; k++) {
    const gs = segments(inp.tMs, cfg.filter.maxGapMs, (i) => usableMask[i] && Number.isFinite(omega[k][i]));
    const d = perSegment(gs, n, (a, b) => derivative(inp.tMs.slice(a, b), omega[k].slice(a, b), cfg.filter.derivativeHalfWindowSec));
    for (let i = 0; i < n; i++) alpha[k][i] = d[i];
  }

  /* 5. move the specific force to the CG first. Gravity is the same at both points, so the rigid-body transfer applies to specific force exactly as to
        acceleration, and the tilt estimate below then sees the CG's own motion (v_dot, v * yaw rate) instead of the sensor's lever-arm terms. */
  const fCg: [number[], number[], number[]] = [nanArray(n), nanArray(n), nanArray(n)];
  const fTilt: [number[], number[], number[]] = [f[0].slice(), f[1].slice(), f[2].slice()];
  for (let i = 0; i < n; i++) {
    if (!usableMask[i]) continue;
    const w: Vec3 = [omega[0][i], omega[1][i], omega[2][i]];
    const al: Vec3 = [alpha[0][i], alpha[1][i], alpha[2][i]];
    if (!w.every(Number.isFinite) || !al.every(Number.isFinite)) continue;
    const v = transferToCg([f[0][i], f[1][i], f[2][i]], w, al, r);
    for (let k = 0; k < 3; k++) { fCg[k][i] = v[k]; fTilt[k][i] = v[k]; }
  }

  /* 6. attitude and gravity */
  const yawForTilt = nanArray(n);
  for (let i = 0; i < n; i++) yawForTilt[i] = Number.isFinite(omega[2][i]) ? omega[2][i] : yawGps ? yawGps[i] : 0;
  const haveSpeed = !!inp.speed && speed.some(Number.isFinite);
  let attitudeMode = cfg.filter.attitude;
  if (attitudeMode !== "level" && !haveSpeed) {
    attitudeMode = "level";
    notes.push("No speed, so roll and pitch cannot be estimated; the car is treated as level. Body roll of 1 degree leaks about 0.017 g into the lateral reading.");
  } else if (attitudeMode === "complementary" && !haveGyro) {
    attitudeMode = "kinematic";
  }
  const { roll, pitch } = estimateAttitude({ tMs: inp.tMs, f: fTilt, omega: haveGyro ? omega : null, speed, yawRate: yawForTilt }, attitudeMode, cfg.filter.attitudeTauSec, cfg.filter.maxGapMs, g0);
  if (attitudeMode === "level") notes.push("Attitude: level (roll and pitch ignored).");
  else notes.push("Attitude: " + attitudeMode + " (roll and pitch estimated from speed, yaw rate" + (attitudeMode === "complementary" ? " and the gyro" : "") + ").");
  if (!cfg.accelIncludesGravity) notes.push("The accelerometer is configured as gravity-free, so no gravity is removed.");

  /* 7. gravity out (once), in the vehicle frame: a = f - g * up_v */
  const out = {
    gx: nanArray(n), gy: nanArray(n), gz: nanArray(n), gxRaw: nanArray(n), gyRaw: nanArray(n),
    correction: nanArray(n), valid: new Array<boolean>(n).fill(false),
  };
  let droppedSpeed = 0, droppedGlitch = 0;
  for (let i = 0; i < n; i++) {
    if (!usableMask[i]) continue;
    const up = upInVehicle(roll[i], pitch[i]);
    const lin = (v: Vec3): Vec3 => (cfg.accelIncludesGravity ? [v[0] - g0 * up[0], v[1] - g0 * up[1], v[2] - g0 * up[2]] : v);
    const aSensor = lin([f[0][i], f[1][i], f[2][i]]);
    out.gxRaw[i] = aSensor[0] / g0;
    out.gyRaw[i] = aSensor[1] / g0;
    if (!Number.isFinite(fCg[0][i])) continue; // without a usable rotation there is no honest CG value for this sample
    const aCg = lin([fCg[0][i], fCg[1][i], fCg[2][i]]);
    out.gx[i] = aCg[0] / g0;
    out.gy[i] = aCg[1] / g0;
    out.gz[i] = aCg[2] / g0;
    out.correction[i] = Math.hypot(aSensor[0] - aCg[0], aSensor[1] - aCg[1]);
    /* validity: moving, finite, not a glitch */
    if (haveSpeed && !(speed[i] >= cfg.validity.minSpeedMps)) { droppedSpeed++; continue; }
    if (Math.hypot(out.gx[i], out.gy[i]) > cfg.validity.maxPlausibleG) { droppedGlitch++; continue; }
    out.valid[i] = true;
  }
  const validCount = out.valid.reduce((k, v) => k + (v ? 1 : 0), 0);
  if (!validCount) notes.push("No valid samples were produced. Check the data fields and the notes above.");

  return {
    n, tMs: inp.tMs, ...out, omega, alpha, roll, pitch, speed, group, mount, notes, config: cfg,
    stats: { samples: n, valid: validCount, droppedGap, droppedSpeed, droppedGlitch, droppedMissing },
  };
}

function mountPlaceholder(R: Mat3): MountEstimate {
  return { ok: false, R, gravity: null, forward: null, left: null, quality: { samples: 0, gravityNorm: NaN, forwardGain: NaN, leftGain: NaN, handednessOk: false }, notes: [] };
}
