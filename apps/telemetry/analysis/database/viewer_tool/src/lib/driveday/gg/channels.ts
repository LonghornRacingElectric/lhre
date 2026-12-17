/* The raw inertial channels LAPDOG carries per lap, so the GG diagram can be computed in the browser.

   Where they come from (orion database, table `dynamics`):
     gps_imu[1..3]   LocusLock PIMU sentence, fields ax, ay, az (m/s2, specific force, sensor axes). This is the only LocusLock inertial data stored;
                     the logger's NMEA parser (apps/BEVO/cand) keeps ax, ay, az and drops anything else the sentence carries (no LocusLock gyro).
     fl_gyro, fr_gyro, bl_gyro, br_gyro[1..3]   the four corner-module gyros over CAN (rad/s). They are the only gyros in the database.
   Each channel is NaN where the sample had no value. */

export const GYRO_CORNERS = ["fl", "fr", "rl", "rr"] as const;
export type GyroCorner = (typeof GYRO_CORNERS)[number];

export const IMU_CHANNELS = [
  "imu_ax", "imu_ay", "imu_az",
  ...GYRO_CORNERS.flatMap((c) => (["x", "y", "z"] as const).map((a) => `gyro_${c}_${a}` as const)),
] as const;
export type ImuChannel = (typeof IMU_CHANNELS)[number];

/** Per-lap inertial channels, aligned with the lap's other channels: `t` is ms from the lap start, one value per sample. */
export interface LapImu {
  t: number[];
  ch: Partial<Record<ImuChannel, number[]>>;
}

/** Builds a lap's inertial series from its samples. Returns undefined when no sample has an accelerometer reading. */
export function lapImuFromSamples(samples: { t: number; values?: Record<string, number> }[], t0: number): LapImu | undefined {
  const ch: Partial<Record<ImuChannel, number[]>> = {};
  for (const key of IMU_CHANNELS) {
    const col = samples.map((s) => {
      const v = s.values?.[key];
      return typeof v === "number" && Number.isFinite(v) ? v : NaN;
    });
    if (col.some(Number.isFinite)) ch[key] = col;
  }
  if (!ch.imu_ax || !ch.imu_ay || !ch.imu_az) return undefined;
  return { t: samples.map((s) => s.t - t0), ch };
}
