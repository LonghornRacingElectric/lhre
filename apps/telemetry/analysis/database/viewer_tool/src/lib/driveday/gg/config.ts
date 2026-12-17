/* Vehicle geometry, sensor mounting, calibration and filter settings for the GG diagram.
   Everything here is a parameter: change it in the GG panel (saved in this browser) or pass your own config to computeGG.

   Coordinates (metres): X forward, Y left, Z up, origin at the centre of the front axle at ground level.
   The CG and the LocusLock positions are in this frame. The lever arm r = sensor - CG is derived, never stored. */

import { IDENTITY_QUAT, sub, type Quat, type Vec3 } from "./vec";

export const STANDARD_GRAVITY = 9.80665;

/** "measured" values came from a tape measure or scale; "estimated" ones are engineering guesses until someone measures. */
export type Provenance = "estimated" | "measured";

export interface GGConfig {
  geometry: { wheelbase: number; frontTrack: number; rearTrack: number; provenance: Provenance };
  cg: { position: Vec3; provenance: Provenance };
  sensor: { position: Vec3; provenance: Provenance };
  /** Accelerometer (LocusLock) axes to vehicle axes. In "auto" mode the rotation is found from the data; "manual" uses `quat`. */
  mount: { mode: "auto" | "manual"; quat: Quat; provenance: Provenance };
  /** Gyro unit axes to vehicle axes (the four corner gyros are assumed to share this mounting until each is measured). */
  gyroMount: { quat: Quat; provenance: Provenance };
  /** Applied in the sensor's own frame, before rotating into the vehicle frame: corrected = (raw - bias) * scale. */
  accelCal: { bias: Vec3; scale: Vec3 };
  gyroCal: { bias: Vec3 };
  /** True when the accelerometer reports specific force (gravity included), as the LocusLock PIMU sentence does. */
  accelIncludesGravity: boolean;
  filter: {
    /** Zero-phase -3 dB cutoff for gyro before it is differentiated. 0 turns it off. */
    gyroCutoffHz: number;
    /** Zero-phase -3 dB cutoff for the accelerometer. 0 turns it off. */
    accelCutoffHz: number;
    /** Half-width of the straight-line fit used for angular acceleration. */
    derivativeHalfWindowSec: number;
    /** A gap longer than this ends a segment: nothing is filtered, differentiated or interpolated across it. */
    maxGapMs: number;
    /** "level" ignores body roll and pitch; "kinematic" estimates them from speed and yaw rate; "complementary" also integrates the gyro. */
    attitude: "level" | "kinematic" | "complementary";
    /** Time constant of the slow correction toward the kinematic tilt estimate. */
    attitudeTauSec: number;
  };
  validity: {
    /** Samples slower than this are left out of the plot and metrics (GPS speed is unreliable near standstill). */
    minSpeedMps: number;
    /** Resultant larger than this many g is treated as a glitch. */
    maxPlausibleG: number;
  };
}

/** Orion's measured dimensions and the engineering estimates for everything else. Replace the estimates once they are measured. */
export const DEFAULT_GG_CONFIG: GGConfig = {
  geometry: { wheelbase: 1.5494, frontTrack: 1.2122, rearTrack: 1.2122, provenance: "measured" },
  cg: { position: [-0.81, 0, 0.29], provenance: "estimated" },
  sensor: { position: [-1.2, 0.1, 0.35], provenance: "estimated" },
  mount: { mode: "auto", quat: IDENTITY_QUAT, provenance: "estimated" },
  gyroMount: { quat: IDENTITY_QUAT, provenance: "estimated" },
  accelCal: { bias: [0, 0, 0], scale: [1, 1, 1] },
  gyroCal: { bias: [0, 0, 0] },
  accelIncludesGravity: true,
  filter: { gyroCutoffHz: 3, accelCutoffHz: 5, derivativeHalfWindowSec: 0.25, maxGapMs: 400, attitude: "complementary", attitudeTauSec: 3 },
  validity: { minSpeedMps: 1, maxPlausibleG: 3.5 },
};

/** Lever arm from the CG to the sensor, in the vehicle frame: r = position of sensor - position of CG. */
export const leverArm = (c: GGConfig): Vec3 => sub(c.sensor.position, c.cg.position);

/** Deep copy with this patch applied. Only the keys you give are replaced. */
export function withConfig(base: GGConfig, patch: DeepPartial<GGConfig>): GGConfig {
  const merge = (a: unknown, b: unknown): unknown => {
    if (b === undefined) return a;
    if (Array.isArray(b) || b === null || typeof b !== "object") return Array.isArray(b) ? b.slice() : b;
    const out: Record<string, unknown> = { ...(a as Record<string, unknown>) };
    for (const k of Object.keys(b)) out[k] = merge((a as Record<string, unknown>)?.[k], (b as Record<string, unknown>)[k]);
    return out;
  };
  return merge(JSON.parse(JSON.stringify(base)), patch) as GGConfig;
}
export type DeepPartial<T> = { [K in keyof T]?: T[K] extends readonly unknown[] ? T[K] : T[K] extends object ? DeepPartial<T[K]> : T[K] };

/** Reads a saved config, keeping every default for anything missing or malformed. */
export function parseGGConfig(raw: unknown): GGConfig {
  if (!raw || typeof raw !== "object") return DEFAULT_GG_CONFIG;
  try { return withConfig(DEFAULT_GG_CONFIG, raw as DeepPartial<GGConfig>); } catch { return DEFAULT_GG_CONFIG; }
}
