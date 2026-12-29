/* Automatic video sync. The video helper matches a GoPro clip's GPS and gyro to the run's GPS track
   (overlay_video/sync_clip.py) and returns `clip_t0_logger_s`, the packet-clock time of video time 0. */

import { frame, type Frame } from "./convert";

/** What the helper sends the sync tool: equal-length arrays on the car's packet clock. `t_s` is Unix seconds. */
export interface SyncTelemetry { t_s: number[]; lat: number[]; lon: number[]; speed_mps: number[] }

/** One check of the sync: the measured value and whether it passed. A value that could not be measured is null. */
export type SyncCheck = [number | null, boolean];

export interface ClipSyncResult {
  ok: boolean;
  error?: string;
  /** Packet-clock time (Unix s) of video time 0. */
  clip_t0_logger_s?: number;
  method?: string;
  checks: Record<string, SyncCheck>;
  /** The clip times (s) of the driving that the correlations used. */
  window?: [number, number];
  duration?: number;
  standard?: { ok: boolean; checks: Record<string, SyncCheck> };
}

/** The helper's view of a sync: running, finished with a result, or the tool itself failed. */
export interface ClipSyncJob { state: "running" | "done" | "error"; result?: ClipSyncResult; error?: string }

interface SyncLap { t0: number; ch: { t: number[] }; pts: ArrayLike<ArrayLike<number>> }

/**
 * The run's GPS track as the sync tool reads it. A lap's `pts` are metres in the track's frame (lat0, lon0),
 * so each fix goes back to a latitude and longitude, and `lap.t0 + ch.t` is its time on the packet clock.
 * Laps overlap by a sample at most, so repeated and backward times are dropped.
 */
export function syncTelemetry(laps: readonly SyncLap[], lat0: number, lon0: number): SyncTelemetry {
  const f: Frame = frame(lat0, lon0);
  const out: SyncTelemetry = { t_s: [], lat: [], lon: [], speed_mps: [] };
  let last = -Infinity;
  for (const lap of [...laps].sort((a, b) => a.t0 - b.t0)) {
    for (let i = 0; i < lap.pts.length; i++) {
      const t = (lap.t0 + lap.ch.t[i]) / 1000, p = lap.pts[i];
      if (!(t > last) || !Number.isFinite(p[0]) || !Number.isFinite(p[1])) continue;
      last = t;
      out.t_s.push(Math.round(t * 1000) / 1000);
      out.lat.push(lat0 + p[1] / f.KY);
      out.lon.push(lon0 + p[0] / f.KX);
      out.speed_mps.push(Number.isFinite(p[2]) ? p[2] : 0);
    }
  }
  return out;
}

/**
 * The offset that `videoTime` takes: the video time, in seconds, at telemetry time zero.
 * Telemetry time zero is `sessionT0Ms` on the packet clock, and video time zero is `clipT0LoggerS`.
 */
export const offsetFromClipSync = (sessionT0Ms: number, clipT0LoggerS: number) => sessionT0Ms / 1000 - clipT0LoggerS;

const LABELS: Record<string, string> = {
  speed_corr: "Speed correlation",
  yaw_corr: "Yaw correlation",
  speed_vs_yaw_s: "Speed and yaw lag differ by",
  gps_track_rms_m: "GPS track distance",
};
const UNITS: Record<string, string> = { speed_vs_yaw_s: " s", gps_track_rms_m: " m" };
const NEEDS: Record<string, string> = { speed_corr: "at least 0.9", yaw_corr: "at least 0.85", speed_vs_yaw_s: "at most 0.3 s", gps_track_rms_m: "at most 3 m" };

/** The checks of a sync as lines of text, in the tool's order. */
export function describeChecks(checks: Record<string, SyncCheck>) {
  return Object.entries(checks).map(([name, [value, pass]]) => ({
    name, pass,
    text: (LABELS[name] ?? name) + " " + (value == null ? "not measured" : value + (UNITS[name] ?? "")) + (pass ? "" : " (needs " + (NEEDS[name] ?? "a better fit") + ")"),
  }));
}

/** A result that can set the offset: it has a time, and it is a number. Whether its checks passed is `result.ok`. */
export const usableSync = (r: ClipSyncResult | undefined): r is ClipSyncResult & { clip_t0_logger_s: number } =>
  !!r && typeof r.clip_t0_logger_s === "number" && Number.isFinite(r.clip_t0_logger_s);
