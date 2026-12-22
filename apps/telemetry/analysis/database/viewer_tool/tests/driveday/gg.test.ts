import { describe, expect, it } from "vitest";
import {
  DEFAULT_GG_CONFIG, STANDARD_GRAVITY, computeGG, computeGGFromPath, lapsToPathInput, derivative, estimateMounting, frictionEnvelope, ggMetrics, leverArm, lapsToGGInput, lowpass, matFromQuat,
  mountFromAxes, parseGGConfig, quatFromAxisAngle, quatFromMat, segments, transferToCg, transpose, validPoints, withConfig, yawRateFromPath,
  cross, isRotation, mulMat, rotX, rotY, rotZ, matMul, norm, sub, add,
  type GGConfig, type GGInput, type GGPoint, type Mat3, type Vec3,
} from "../../src/lib/driveday/gg";

const g = STANDARD_GRAVITY;
const deg = (r: number) => (r * 180) / Math.PI;

/** A planar drive with a known speed and yaw rate, seen by a sensor at lever arm r from the CG and turned by R (sensor -> vehicle). Gravity included, car level. */
function simulate(o: {
  seconds?: number; hz?: number; jitterMs?: number;
  v: (t: number) => number; dv: (t: number) => number;
  w: (t: number) => number; dw: (t: number) => number;
  r?: Vec3; mount?: Mat3; extraOmega?: (t: number) => Vec3; extraAlpha?: (t: number) => Vec3;
}) {
  const T = o.seconds ?? 20, hz = o.hz ?? 50;
  const r = o.r ?? leverArm(DEFAULT_GG_CONFIG);
  const R = o.mount ?? [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
  const Rt = transpose(R); // vehicle -> sensor
  const tMs: number[] = [], ax: number[] = [], ay: number[] = [], az: number[] = [];
  const gx: number[] = [], gy: number[] = [], gz: number[] = [];
  const speed: number[] = [], yaw: number[] = [];
  const truth: { gx: number; gy: number; gz: number }[] = [];
  let seed = 7;
  const rnd = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);
  for (let i = 0; i < T * hz; i++) {
    const t = i / hz + ((o.jitterMs ?? 0) * (rnd() - 0.5)) / 1000;
    const v = o.v(t), w = o.w(t);
    const omega: Vec3 = add([0, 0, w], o.extraOmega ? o.extraOmega(t) : [0, 0, 0]);
    const alpha: Vec3 = add([0, 0, o.dw(t)], o.extraAlpha ? o.extraAlpha(t) : [0, 0, 0]);
    // planar motion in body axes, no side slip: a = [v_dot, v * yaw, 0]
    const aCg: Vec3 = [o.dv(t), v * w, 0];
    const aSensor = add(add(aCg, cross(alpha, r)), cross(omega, cross(omega, r)));
    const fVehicle = add(aSensor, [0, 0, g]);
    const fSensor = mulMat(Rt, fVehicle);
    tMs.push(t * 1000); ax.push(fSensor[0]); ay.push(fSensor[1]); az.push(fSensor[2]);
    gx.push(omega[0]); gy.push(omega[1]); gz.push(omega[2]); // gyro already in the vehicle frame (identity gyro mount)
    speed.push(v); yaw.push(w);
    truth.push({ gx: aCg[0] / g, gy: aCg[1] / g, gz: 0 });
  }
  const input: GGInput = { tMs, accel: [ax, ay, az], gyro: [gx, gy, gz], speed, yawRateGps: yaw };
  return { input, truth };
}

const level = (cfg: Partial<GGConfig["filter"]> = {}): GGConfig => withConfig(DEFAULT_GG_CONFIG, {
  filter: { attitude: "level", gyroCutoffHz: 12, accelCutoffHz: 20, derivativeHalfWindowSec: 0.1, ...cfg },
  validity: { minSpeedMps: 0 },
});
const maxErr = (res: { gx: number[]; gy: number[] }, truth: { gx: number; gy: number }[], skip = 15) => {
  let e = 0;
  for (let i = skip; i < truth.length - skip; i++) e = Math.max(e, Math.abs(res.gx[i] - truth[i].gx), Math.abs(res.gy[i] - truth[i].gy));
  return e;
};
const aMount = (): Mat3 => matMul(rotZ(0.35), matMul(rotY(-0.9), rotX(1.2)));

describe("configuration", () => {
  it("derives the lever arm from the two positions", () => {
    const r = leverArm(DEFAULT_GG_CONFIG);
    expect(r[0]).toBeCloseTo(-0.39, 12);
    expect(r[1]).toBeCloseTo(0.1, 12);
    expect(r[2]).toBeCloseTo(0.06, 12);
  });

  it("changes the CG and the sensor independently and labels estimates", () => {
    const moved = withConfig(DEFAULT_GG_CONFIG, { cg: { position: [-0.8, 0, 0.3], provenance: "measured" } });
    expect(leverArm(moved)[0]).toBeCloseTo(-0.4, 12);
    expect(leverArm(DEFAULT_GG_CONFIG)[0]).toBeCloseTo(-0.39, 12); // the default is untouched
    expect(DEFAULT_GG_CONFIG.cg.provenance).toBe("estimated");
    expect(DEFAULT_GG_CONFIG.geometry.provenance).toBe("measured");
    expect(DEFAULT_GG_CONFIG.geometry.wheelbase).toBe(1.5494);
  });

  it("keeps defaults for missing or malformed saved config", () => {
    expect(parseGGConfig(null)).toEqual(DEFAULT_GG_CONFIG);
    expect(parseGGConfig({ sensor: { position: [0, 0, 0] } }).filter).toEqual(DEFAULT_GG_CONFIG.filter);
  });
});

describe("rigid-body transfer to the CG", () => {
  it("recovers a_CG from a_sensor = a_CG + alpha x r + omega x (omega x r) with all three rotation axes", () => {
    const aCg: Vec3 = [3.1, -7.4, 0.8], omega: Vec3 = [0.4, -0.3, 1.2], alpha: Vec3 = [2.0, -1.5, 3.3], r: Vec3 = [-0.39, 0.1, 0.06];
    const aSensor = add(add(aCg, cross(alpha, r)), cross(omega, cross(omega, r)));
    const back = transferToCg(aSensor, omega, alpha, r);
    for (let k = 0; k < 3; k++) expect(back[k]).toBeCloseTo(aCg[k], 12);
  });

  it("is the identity when the sensor is at the CG (zero lever arm)", () => {
    const a: Vec3 = [1, 2, 3];
    expect(transferToCg(a, [1, 1, 1], [2, 2, 2], [0, 0, 0])).toEqual(a);
    const cfg = withConfig(level(), { sensor: { position: DEFAULT_GG_CONFIG.cg.position } });
    const { input } = simulate({ v: () => 10, dv: () => 0, w: (t) => 0.5 * Math.sin(t), dw: (t) => 0.5 * Math.cos(t) });
    const res = computeGG(input, withConfig(cfg, { mount: { mode: "manual" } }));
    for (let i = 20; i < res.n - 20; i++) expect(res.correction[i]).toBeCloseTo(0, 9);
  });

  it("matches the textbook yaw-only terms", () => {
    // omega = (0,0,w), alpha = (0,0,al), r = (rx, ry, 0):  alpha x r = al*(-ry, rx, 0);  omega x (omega x r) = -w^2 (rx, ry, 0)
    const w = 0.9, al = 2.5, r: Vec3 = [-0.39, 0.1, 0.06];
    const aS: Vec3 = [5, 6, 0];
    const a = transferToCg(aS, [0, 0, w], [0, 0, al], r);
    expect(a[0]).toBeCloseTo(5 - al * -r[1] + w * w * r[0], 12);
    expect(a[1]).toBeCloseTo(6 - al * r[0] + w * w * r[1], 12);
  });
});

describe("GG pipeline", () => {
  it("stationary: longitudinal, lateral and vertical linear acceleration are about zero", () => {
    const { input } = simulate({ seconds: 5, v: () => 0, dv: () => 0, w: () => 0, dw: () => 0, mount: aMount() });
    const cfg = withConfig(level(), { mount: { mode: "manual", quat: quatFromMat(aMount()) } });
    const res = computeGG(input, cfg);
    for (let i = 5; i < res.n - 5; i++) {
      expect(Math.abs(res.gx[i])).toBeLessThan(1e-9);
      expect(Math.abs(res.gy[i])).toBeLessThan(1e-9);
      expect(Math.abs(res.gz[i])).toBeLessThan(1e-9);
    }
  });

  it("straight-line acceleration and braking move along the longitudinal axis, with the right signs", () => {
    const acc = (t: number) => (t < 5 ? 3 : t < 10 ? 0 : -6);
    const v = (t: number) => (t < 5 ? 5 + 3 * t : t < 10 ? 20 : 20 - 6 * (t - 10));
    const { input, truth } = simulate({ seconds: 13, v, dv: acc, w: () => 0, dw: () => 0, mount: aMount() });
    const res = computeGG(input, withConfig(level(), { mount: { mode: "manual", quat: quatFromMat(aMount()) } }));
    const at = (s: number) => Math.round(s * 50);
    expect(res.gx[at(2.5)]).toBeCloseTo(3 / g, 3); // accelerating is positive
    expect(res.gx[at(11.5)]).toBeCloseTo(-6 / g, 3); // braking is negative
    expect(Math.abs(res.gy[at(2.5)])).toBeLessThan(1e-3);
    expect(Math.abs(res.gy[at(11.5)])).toBeLessThan(1e-3);
    expect(maxErr(res, truth)).toBeLessThan(0.02);
  });

  it("steady-state left cornering is lateral and positive to the left, and the lever arm correction matters", () => {
    const { input, truth } = simulate({ seconds: 8, v: () => 10, dv: () => 0, w: () => 0.8, dw: () => 0, mount: aMount() });
    const res = computeGG(input, withConfig(level(), { mount: { mode: "manual", quat: quatFromMat(aMount()) } }));
    const i = 200;
    expect(res.gy[i]).toBeCloseTo((10 * 0.8) / g, 3);
    expect(Math.abs(res.gx[i])).toBeLessThan(1e-3);
    expect(res.gy[i]).toBeGreaterThan(0);
    // the uncorrected sensor value is off by the centripetal term: omega^2 * r = 0.64 * (0.39, -0.1)
    expect(res.gxRaw[i]).toBeCloseTo((0.64 * 0.39) / g, 3);
    expect(res.gyRaw[i]).toBeCloseTo((10 * 0.8 - 0.64 * 0.1) / g, 3);
    expect(maxErr(res, truth)).toBeLessThan(0.01);
  });

  it("right cornering is negative lateral G", () => {
    const { input } = simulate({ seconds: 6, v: () => 10, dv: () => 0, w: () => -0.8, dw: () => 0 });
    const res = computeGG(input, withConfig(level(), { mount: { mode: "manual" } }));
    expect(res.gy[150]).toBeLessThan(-0.7);
  });

  it("recovers CG acceleration through a varying yaw rate (angular acceleration term)", () => {
    const w = (t: number) => 1.1 * Math.sin(2 * Math.PI * 0.4 * t);
    const dw = (t: number) => 1.1 * 2 * Math.PI * 0.4 * Math.cos(2 * Math.PI * 0.4 * t);
    const v = (t: number) => 12 + 3 * Math.sin(0.5 * t);
    const dv = (t: number) => 1.5 * Math.cos(0.5 * t);
    const { input, truth } = simulate({ seconds: 20, v, dv, w, dw, mount: aMount(), jitterMs: 4 });
    const res = computeGG(input, withConfig(level(), { mount: { mode: "manual", quat: quatFromMat(aMount()) } }));
    expect(maxErr(res, truth)).toBeLessThan(0.02);
    // the alpha x r term alone is up to ~ 2.8 rad/s2 * 0.39 m = 1.1 m/s2 = 0.11 g, so the correction is not negligible
    const biggest = Math.max(...res.correction.filter(Number.isFinite));
    expect(biggest).toBeGreaterThan(0.8);
  });

  it("uses roll and pitch rates too (non-planar rotation)", () => {
    const { input, truth } = simulate({
      seconds: 15, v: () => 10, dv: () => 0, w: (t) => 0.6 * Math.sin(t), dw: (t) => 0.6 * Math.cos(t),
      extraOmega: (t) => [0.5 * Math.sin(1.3 * t), 0.4 * Math.cos(0.9 * t), 0],
      extraAlpha: (t) => [0.5 * 1.3 * Math.cos(1.3 * t), -0.4 * 0.9 * Math.sin(0.9 * t), 0],
    });
    // truth used a planar a_cg, rotation terms included, so the correction must recover it
    const res = computeGG(input, withConfig(level(), { mount: { mode: "manual" } }));
    expect(maxErr(res, truth)).toBeLessThan(0.02);
    // dropping the roll and pitch rates must make it worse: they are not ignored
    const planar = { ...input, gyro: [input.gyro![0].map(() => 0), input.gyro![1].map(() => 0), input.gyro![2]] as GGInput["gyro"] };
    expect(maxErr(computeGG(planar, withConfig(level(), { mount: { mode: "manual" } })), truth)).toBeGreaterThan(maxErr(res, truth));
  });

  it("works on 10 Hz data with uneven timestamps", () => {
    const w = (t: number) => 0.8 * Math.sin(2 * Math.PI * 0.25 * t);
    const dw = (t: number) => 0.8 * 2 * Math.PI * 0.25 * Math.cos(2 * Math.PI * 0.25 * t);
    const { input, truth } = simulate({ seconds: 30, hz: 10, jitterMs: 20, v: () => 11, dv: () => 0, w, dw });
    const res = computeGG(input, withConfig(level({ gyroCutoffHz: 4, accelCutoffHz: 0, derivativeHalfWindowSec: 0.25 }), { mount: { mode: "manual" } }));
    expect(maxErr(res, truth, 5)).toBeLessThan(0.04);
  });

  it("does not interpolate across a gap and drops missing samples", () => {
    const { input } = simulate({ seconds: 12, hz: 20, v: () => 10, dv: () => 0, w: () => 0.5, dw: () => 0 });
    const t = input.tMs;
    const cut = t.map((_, i) => i).filter((i) => !(i >= 100 && i < 140)); // a 2 s hole
    const pick = (a: number[]) => cut.map((i) => a[i]);
    const holed: GGInput = { tMs: pick(t), accel: [pick(input.accel[0]), pick(input.accel[1]), pick(input.accel[2])], gyro: [pick(input.gyro![0]), pick(input.gyro![1]), pick(input.gyro![2])], speed: pick(input.speed!), yawRateGps: pick(input.yawRateGps!) };
    holed.accel[0][30] = NaN; // a dropped value
    const res = computeGG(holed, withConfig(level(), { mount: { mode: "manual" } }));
    expect(res.stats.droppedMissing).toBe(1);
    expect(res.valid[30]).toBe(false);
    expect(segments(holed.tMs, 400).length).toBe(2);
    // right at the edges of the gap there are enough samples on each side, and every value is finite and sane
    for (let i = 0; i < res.n; i++) if (res.valid[i]) expect(Math.abs(res.gy[i])).toBeLessThan(1);
  });

  it("drops slow samples and glitches from the valid set", () => {
    const { input } = simulate({ seconds: 6, v: (t) => (t < 2 ? 0.2 : 10), dv: () => 0, w: () => 0.3, dw: () => 0 });
    input.accel[0][150] += 200; // a glitch
    const res = computeGG(input, withConfig(DEFAULT_GG_CONFIG, { mount: { mode: "manual" }, filter: { attitude: "level", accelCutoffHz: 0 } }));
    expect(res.valid[10]).toBe(false); // standing still
    expect(res.valid[150]).toBe(false); // glitch
    expect(res.stats.droppedSpeed).toBeGreaterThan(0);
    expect(res.stats.droppedGlitch).toBeGreaterThan(0);
  });

  it("reports honestly when there is no gyro and no yaw rate", () => {
    const { input } = simulate({ seconds: 4, v: () => 10, dv: () => 0, w: () => 0, dw: () => 0 });
    const res = computeGG({ tMs: input.tMs, accel: input.accel, speed: input.speed }, withConfig(level(), { mount: { mode: "manual" } }));
    expect(res.notes.join(" ")).toMatch(/lever-arm correction could not be applied/i);
  });
});

describe("sensor orientation", () => {
  const w = (t: number) => 1.0 * Math.sin(2 * Math.PI * 0.3 * t) + 0.3 * Math.sin(2 * Math.PI * 0.11 * t);
  const dw = (t: number) => 1.0 * 2 * Math.PI * 0.3 * Math.cos(2 * Math.PI * 0.3 * t) + 0.3 * 2 * Math.PI * 0.11 * Math.cos(2 * Math.PI * 0.11 * t);
  const v = (t: number) => 14 + 5 * Math.sin(0.7 * t);
  const dv = (t: number) => 3.5 * Math.cos(0.7 * t);

  it("finds an arbitrary mounting from the data alone", () => {
    const R = aMount();
    const { input } = simulate({ seconds: 40, v, dv, w, dw, mount: R, jitterMs: 3 });
    const est = estimateMounting({ tMs: input.tMs, accel: input.accel, speed: input.speed!, yawRate: input.yawRateGps! }, { maxGapMs: 400, leverArm: leverArm(DEFAULT_GG_CONFIG) });
    expect(est.ok).toBe(true);
    expect(isRotation(est.R, 1e-6)).toBe(true);
    for (let k = 0; k < 3; k++) {
      const d = Math.acos(Math.min(1, R[k][0] * est.R[k][0] + R[k][1] * est.R[k][1] + R[k][2] * est.R[k][2]));
      expect(deg(d)).toBeLessThan(1.5);
    }
    expect(est.quality.handednessOk).toBe(true);
    expect(est.quality.gravityNorm).toBeGreaterThan(9.6);
    expect(est.quality.gravityNorm).toBeLessThan(10.0);
  });

  it("gives the same physical answer however the sensor is turned, and a different one if the wrong rotation is assumed", () => {
    const mounts: Mat3[] = [aMount(), rotX(Math.PI / 2), matMul(rotZ(Math.PI), rotX(Math.PI))];
    const results = mounts.map((m) => {
      const { input } = simulate({ seconds: 25, v, dv, w, dw, mount: m });
      return computeGG(input, withConfig(level(), { mount: { mode: "manual", quat: quatFromMat(m) } }));
    });
    for (let i = 25; i < results[0].n - 25; i += 7) for (const r of results.slice(1)) {
      expect(r.gx[i]).toBeCloseTo(results[0].gx[i], 8);
      expect(r.gy[i]).toBeCloseTo(results[0].gy[i], 8);
    }
    const { input } = simulate({ seconds: 25, v, dv, w, dw, mount: mounts[0] });
    const wrong = computeGG(input, withConfig(level(), { mount: { mode: "manual", quat: quatFromMat(mounts[1]) } }));
    let diff = 0;
    for (let i = 40; i < wrong.n - 40; i++) diff = Math.max(diff, Math.abs(wrong.gy[i] - results[0].gy[i]));
    expect(diff).toBeGreaterThan(0.1);
  });

  it("auto mode produces the CG values end to end with no mounting given", () => {
    const { input, truth } = simulate({ seconds: 40, v, dv, w, dw, mount: aMount(), jitterMs: 3 });
    const res = computeGG(input, withConfig(level(), { mount: { mode: "auto" } }));
    expect(res.mount.ok).toBe(true);
    expect(maxErr(res, truth, 30)).toBeLessThan(0.03);
  });

  it("round-trips rotations through quaternions", () => {
    const R = aMount();
    const back = matFromQuat(quatFromMat(R));
    for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) expect(back[i][j]).toBeCloseTo(R[i][j], 12);
    const q = quatFromAxisAngle([0, 0, 1], Math.PI / 2);
    const x = mulMat(matFromQuat(q), [1, 0, 0]);
    expect(x[0]).toBeCloseTo(0, 12);
    expect(x[1]).toBeCloseTo(1, 12); // +90 degrees yaw takes forward to left: counter-clockwise from above
    const m = mountFromAxes([0, 0, 1], [1, 0, 0])!;
    expect(m[1]).toEqual([0, 1, 0]); // Y = Z x X points left
  });
});

describe("attitude and gravity", () => {
  it("level, kinematic and complementary attitude agree on a level drive", () => {
    const w = (t: number) => 0.8 * Math.sin(0.9 * t), dw = (t: number) => 0.72 * Math.cos(0.9 * t);
    const { input, truth } = simulate({ seconds: 40, v: () => 11, dv: () => 0, w, dw });
    for (const attitude of ["level", "kinematic", "complementary"] as const) {
      const res = computeGG(input, withConfig(level({ attitude }), { mount: { mode: "manual" } }));
      expect(maxErr(res, truth, 60)).toBeLessThan(0.05);
    }
  });

  it("removes gravity exactly once and honours a gravity-free accelerometer", () => {
    const { input } = simulate({ seconds: 4, v: () => 10, dv: () => 0, w: () => 0, dw: () => 0 });
    const withG = computeGG(input, withConfig(level(), { mount: { mode: "manual" } }));
    expect(Math.abs(withG.gz[100])).toBeLessThan(1e-9);
    const noG: GGInput = { ...input, accel: [input.accel[0], input.accel[1], input.accel[2].map((v) => v - g)] };
    const res = computeGG(noG, withConfig(level(), { mount: { mode: "manual" }, accelIncludesGravity: false }));
    expect(Math.abs(res.gz[100])).toBeLessThan(1e-9);
  });

  it("a stationary car tilted 3 degrees leaks gravity unless the tilt is known (the reason attitude matters)", () => {
    const phi = (3 * Math.PI) / 180;
    const tMs = Array.from({ length: 200 }, (_, i) => i * 20);
    const fy = g * Math.sin(phi), fz = g * Math.cos(phi);
    const input: GGInput = { tMs, accel: [tMs.map(() => 0), tMs.map(() => fy), tMs.map(() => fz)], speed: tMs.map(() => 0), yawRateGps: tMs.map(() => 0) };
    const res = computeGG(input, withConfig(level(), { mount: { mode: "manual" } }));
    expect(res.gy[100]).toBeCloseTo(Math.sin(phi), 3); // 0.052 g that is only gravity, if tilt is ignored
    const kin = computeGG(input, withConfig(level({ attitude: "kinematic" }), { mount: { mode: "manual" } }));
    expect(Math.abs(kin.gy[100])).toBeLessThan(0.003);
  });
});

describe("signal helpers", () => {
  it("low-pass keeps DC and slow motion, and removes fast noise, on uneven steps", () => {
    const t = Array.from({ length: 1000 }, (_, i) => i * 5 + (i % 3));
    const fast = lowpass(t, t.map((ms) => 2 + Math.sin(2 * Math.PI * 25 * (ms / 1000))), 3).slice(250, 750);
    expect(Math.abs(fast.reduce((a, b) => a + b, 0) / fast.length - 2)).toBeLessThan(0.05);
    expect(Math.max(...fast) - Math.min(...fast)).toBeLessThan(0.2); // 25 Hz comes down to under 10 percent amplitude
    const slow = lowpass(t, t.map((ms) => Math.sin(2 * Math.PI * 0.3 * (ms / 1000))), 3).slice(100, 900);
    expect(Math.max(...slow)).toBeGreaterThan(0.97); // 0.3 Hz passes almost untouched
  });

  it("derivative is exact on a ramp and accurate on a sine, on uneven steps", () => {
    const t = Array.from({ length: 100 }, (_, i) => i * 20 + (i % 4) * 3);
    const ramp = t.map((ms) => 5 + 3 * (ms / 1000));
    expect(derivative(t, ramp, 0.15)[50]).toBeCloseTo(3, 9);
    const s = t.map((ms) => Math.sin(ms / 1000));
    expect(derivative(t, s, 0.15)[50]).toBeCloseTo(Math.cos(t[50] / 1000), 2);
    expect(Number.isNaN(derivative([0, 100], [0, 1], 0.5)[0])).toBe(true); // two samples are not enough
  });

  it("splits at gaps, repeats and bad samples", () => {
    expect(segments([0, 10, 20, 500, 510, 510, 520], 100)).toEqual([[0, 3], [3, 5], [5, 7]]);
    expect(segments([0, 10, NaN, 30, 40], 100)).toEqual([[0, 2], [3, 5]]);
  });

  it("finds yaw rate from a circular GPS path", () => {
    const R = 8, w = 0.9, n = 200;
    const t = Array.from({ length: n }, (_, i) => i * 100);
    const x = t.map((ms) => R * Math.sin(w * ms / 1000)), y = t.map((ms) => R * (1 - Math.cos(w * ms / 1000))); // starts heading +x, turning left
    const sp = t.map(() => R * w);
    const yr = yawRateFromPath(t, x, y, sp, 400);
    expect(yr[100]).toBeCloseTo(w, 1);
    expect(yr[100]).toBeGreaterThan(0); // left turn is positive
  });
});

describe("metrics and envelope", () => {
  it("measures the extremes from valid samples only", () => {
    const { input } = simulate({ seconds: 20, v: () => 10, dv: () => 0, w: () => 0.5, dw: () => 0 });
    const res = computeGG(input, withConfig(level(), { mount: { mode: "manual" } }));
    const pts = validPoints(res);
    const m = ggMetrics(pts);
    expect(m.samples).toBe(pts.length);
    expect(m.maxLeftG!.value).toBeCloseTo((10 * 0.5) / g, 3);
    expect(m.maxRightG!.value).toBeLessThan(0.01 + 0); // no right turns: the most negative lateral is about zero or below
    expect(m.maxResultantG!.value).toBeGreaterThan(0.5);
    expect(m.avgSpeedMps).toBeCloseTo(10, 6);
    expect(m.maxSpeedMps).toBeCloseTo(10, 6);
  });

  it("builds an envelope that follows an uneven limit", () => {
    const pts: GGPoint[] = [];
    for (let k = 0; k < 4000; k++) {
      const a = -Math.PI + (k / 4000) * 2 * Math.PI;
      const limit = Math.cos(a) >= 0 ? 1.0 : 1.6; // brakes harder than it accelerates
      const r = limit * (0.5 + 0.5 * ((k * 37) % 100) / 100);
      pts.push({ i: k, gx: r * Math.cos(a), gy: r * Math.sin(a), speed: 10, tMs: k, group: 0 });
    }
    const env = frictionEnvelope(pts, { pct: 0.99 })!;
    expect(env).not.toBeNull();
    const braking = env.find((e) => Math.abs(e.angle - Math.PI) < 0.2)!;
    const accel = env.find((e) => Math.abs(e.angle) < 0.2)!;
    expect(braking.radius).toBeGreaterThan(accel.radius * 1.3);
    expect(frictionEnvelope(pts.slice(0, 5))).toBeNull(); // not enough coverage
  });
});

describe("laps to input", () => {
  it("joins laps, keeps them apart with gaps, and carries the lap index", () => {
    const mk = (t0: number, n = 30) => ({
      t0, ch: { t: Array.from({ length: n }, (_, i) => i * 100) },
      pts: Array.from({ length: n }, (_, i) => [i * 1.0, 0, 10]),
      imu: { t: Array.from({ length: n }, (_, i) => i * 100), ch: { imu_ax: Array(n).fill(0), imu_ay: Array(n).fill(0), imu_az: Array(n).fill(g), gyro_fl_z: Array(n).fill(0.1), gyro_fr_z: Array(n).fill(0.3), gyro_fl_x: Array(n).fill(0), gyro_fl_y: Array(n).fill(0), gyro_fr_x: Array(n).fill(0), gyro_fr_y: Array(n).fill(0) } },
    });
    const inp = lapsToGGInput([mk(0), mk(60_000)])!;
    expect(inp.tMs.length).toBe(60);
    expect(inp.group!.filter((x) => x === 1).length).toBe(30);
    expect(inp.gyro![2][0]).toBeCloseTo(0.2, 12); // mean of the two corner gyros
    expect(segments(inp.tMs, 400).length).toBe(2);
    expect(lapsToGGInput([{ t0: 0, ch: { t: [] }, pts: [] }])).toBeNull(); // no inertial data
  });
});

describe("helpers", () => {
  it("vector helpers behave", () => {
    expect(norm(sub([3, 4, 0], [0, 0, 0]))).toBe(5);
    expect(cross([1, 0, 0], [0, 1, 0])).toEqual([0, 0, 1]);
  });
});

describe("GPS-only mode", () => {
  /** A car whose CG follows a known path with zero side slip; the antenna sits at the lever arm from the CG and is what the GPS sees. */
  function track(hz: number, seconds: number, psiOf: (t: number) => number, v: number) {
    const r = leverArm(DEFAULT_GG_CONFIG);
    const tMs: number[] = [], x: number[] = [], y: number[] = [], truth: { gx: number; gy: number }[] = [];
    let cx = 0, cy = 0;
    const dt = 1 / hz;
    for (let i = 0; i < seconds * hz; i++) {
      const t = i * dt, psi = psiOf(t);
      const dpsi = (psiOf(t + 1e-4) - psiOf(t - 1e-4)) / 2e-4;
      tMs.push(t * 1000);
      x.push(cx + r[0] * Math.cos(psi) - r[1] * Math.sin(psi));
      y.push(cy + r[0] * Math.sin(psi) + r[1] * Math.cos(psi));
      truth.push({ gx: 0, gy: (v * dpsi) / g });
      // integrate the CG with the midpoint rule
      const pm = psiOf(t + dt / 2);
      cx += v * Math.cos(pm) * dt; cy += v * Math.sin(pm) * dt;
    }
    return { tMs, x, y, truth };
  }
  const cfg = withConfig(DEFAULT_GG_CONFIG, { validity: { minSpeedMps: 0 } });

  it("recovers a steady circle's lateral G from the track alone, with no accelerometer", () => {
    const v = 7.2, R = 9;
    const { tMs, x, y } = track(10, 30, (t) => (v / R) * t, v);
    const res = computeGGFromPath({ tMs, x, y }, cfg);
    const i = 150;
    expect(res.gy[i]).toBeCloseTo(v * v / R / g, 1); // 0.59 g, to 0.05 g
    expect(Math.abs(res.gx[i])).toBeLessThan(0.03);
    expect(res.gy[i]).toBeGreaterThan(0); // CCW, a left turn, is positive
    expect(res.notes.join(" ")).toMatch(/GPS only/);
  });

  it("applies the lever arm: a changing yaw rate is recovered at the CG, not at the antenna", () => {
    const v = 12;
    const { tMs, x, y, truth } = track(20, 40, (t) => 0.5 * Math.sin(2 * Math.PI * 0.25 * t), v);
    const res = computeGGFromPath({ tMs, x, y }, cfg);
    let e = 0;
    for (let i = 60; i < truth.length - 60; i++) e = Math.max(e, Math.abs(res.gy[i] - truth[i].gy), Math.abs(res.gx[i] - truth[i].gx));
    expect(e).toBeLessThan(0.08);
    const moved = Math.max(...res.correction.filter(Number.isFinite));
    expect(moved).toBeGreaterThan(0.2); // the correction is not negligible
  });

  it("turns right as negative and works on laps with no inertial data", () => {
    const v = 7.2, R = 9;
    const { tMs, x, y } = track(10, 20, (t) => -(v / R) * t, v);
    expect(computeGGFromPath({ tMs, x, y }, cfg).gy[100]).toBeLessThan(-0.4);
    const lap = { t0: 5000, ch: { t: tMs }, pts: tMs.map((_, i) => [x[i], y[i], v]) };
    const inp = lapsToPathInput([lap])!;
    expect(inp.tMs[0]).toBe(5000);
    expect(inp.x.length).toBe(tMs.length);
    expect(lapsToPathInput([{ t0: 0, ch: { t: [0, 1] }, pts: [[0, 0, 0], [1, 0, 0]] }])).toBeNull();
  });
});
