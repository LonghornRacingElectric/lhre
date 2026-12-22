/* Tire data for LAPDOG's tire viewer.
   This shape is the contract with Trackside Live: write a `tires` object in this form into a session export
   (SessionExport.tires) and LAPDOG shows it. Until real data exists, `sampleTireData()` fills the viewer.
   Units: psi, degrees C, Shore A, millimetres. */

export const CORNERS = ["FL", "FR", "RL", "RR"] as const;
export type Corner = (typeof CORNERS)[number];
export type Corners<T> = Record<Corner, T>;

export const CORNER_NAMES: Corners<string> = { FL: "Front left", FR: "Front right", RL: "Rear left", RR: "Rear right" };

/** Tread temperature across the tire. inner = toward the car's centreline, outer = away from it. */
export interface TireTemps { inner: number | null; mid: number | null; outer: number | null }
export interface TireReading { psi: number | null; temp: TireTemps }

/** One run: readings taken in the pits before it went out and after it came back.
    t0 / t1 (optional) are when the run started and ended on the logger clock, in ms, the same clock as the laps.
    With them the viewer follows the timeline exactly; without them it shares the day evenly between the runs. */
export interface TireRun { run: number; label?: string; t0?: number; t1?: number; before: Corners<TireReading>; after: Corners<TireReading> }

/** Whole-day numbers: Shore A at the beginning and end of the day, and physical wear in mm. */
export interface TireDay {
  compound?: string;
  shoreStart: Corners<number | null>;
  shoreEnd: Corners<number | null>;
  wearStartMm: Corners<number | null>;
  wearEndMm: Corners<number | null>;
}

export interface TireData { source: "sample" | "trackside"; runs: TireRun[]; day: TireDay }

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const corners = <T>(make: (c: Corner) => T): Corners<T> => ({ FL: make("FL"), FR: make("FR"), RL: make("RL"), RR: make("RR") });
const emptyTemps = (): TireTemps => ({ inner: null, mid: null, outer: null });

/** Mean of the temperatures that are present, or null. */
export function meanTemp(t: TireTemps): number | null {
  const v = [t.inner, t.mid, t.outer].filter((x): x is number => x != null);
  return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
}

/** Inner minus outer. Positive means the inside is hotter, which usually points to too much negative camber. */
export function innerOuterSpread(t: TireTemps): number | null {
  return t.inner != null && t.outer != null ? t.inner - t.outer : null;
}

export function delta(a: number | null, b: number | null): number | null {
  return a != null && b != null ? b - a : null;
}

function readReading(raw: unknown): TireReading {
  const r = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const t = (r.temp && typeof r.temp === "object" ? r.temp : {}) as Record<string, unknown>;
  return { psi: num(r.psi), temp: { inner: num(t.inner), mid: num(t.mid), outer: num(t.outer) } };
}
function readCorners<T>(raw: unknown, read: (v: unknown) => T): Corners<T> {
  const r = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  return corners((c) => read(r[c]));
}

/** Accept whatever Trackside wrote; keep what is usable. Returns undefined when there is nothing to show. */
export function parseTireData(raw: unknown): TireData | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const r = raw as Record<string, unknown>;
  const runs: TireRun[] = (Array.isArray(r.runs) ? r.runs : [])
    .filter((x): x is Record<string, unknown> => !!x && typeof x === "object")
    .map((x, i) => ({
      run: num(x.run) ?? i + 1,
      label: typeof x.label === "string" ? x.label : undefined,
      t0: num(x.t0) ?? undefined,
      t1: num(x.t1) ?? undefined,
      before: readCorners(x.before, readReading),
      after: readCorners(x.after, readReading),
    }))
    .sort((a, b) => a.run - b.run);
  const d = (r.day && typeof r.day === "object" ? r.day : {}) as Record<string, unknown>;
  const day: TireDay = {
    compound: typeof d.compound === "string" ? d.compound : undefined,
    shoreStart: readCorners(d.shoreStart, num),
    shoreEnd: readCorners(d.shoreEnd, num),
    wearStartMm: readCorners(d.wearStartMm, num),
    wearEndMm: readCorners(d.wearEndMm, num),
  };
  const hasDay = CORNERS.some((c) => day.shoreStart[c] != null || day.shoreEnd[c] != null || day.wearStartMm[c] != null || day.wearEndMm[c] != null);
  const hasRunReadings = runs.some((run) =>
    [...CORNERS].some((c) => [run.before[c], run.after[c]].some((reading) =>
      reading.psi != null || reading.temp.inner != null || reading.temp.mid != null || reading.temp.outer != null,
    )),
  );
  if (!hasRunReadings && !hasDay) return undefined;
  return { source: "trackside", runs, day };
}

function hasCompleteRunTimes(data: TireData): boolean {
  return data.runs.every((run) => run.t0 != null && run.t1 != null);
}

/** Keep timed tire runs that overlap this course; untimed data has no course key to filter by. */
export function tireDataForCourse(data: TireData, start: number, end: number): TireData {
  if (!hasCompleteRunTimes(data)) return data;
  return { ...data, runs: data.runs.filter((run) => run.t1! > start && run.t0! < end) };
}

/** Absolute time at which selecting a run should place the playhead. */
export function tireRunStart(data: TireData, index: number, dayStart: number, dayEnd: number): number | null {
  const run = data.runs[index];
  if (!run || !data.runs.length) return null;
  return hasCompleteRunTimes(data)
    ? run.t0!
    : dayStart + (index / data.runs.length) * (dayEnd - dayStart);
}

/** Where the playhead is in the tire data: which run, and how far through it (0 to 1).
    `abs` is the playhead on the logger clock (ms). `dayStart` and `dayEnd` bound the session on that clock. */
export function tireClock(data: TireData, abs: number, dayStart: number, dayEnd: number): { index: number; progress: number } {
  const n = data.runs.length;
  if (!n) return { index: 0, progress: 0 };
  if (hasCompleteRunTimes(data)) {
    for (let i = 0; i < n; i++) {
      const { t0, t1 } = data.runs[i];
      if (abs < t1! || i === n - 1) return { index: i, progress: abs <= t0! ? 0 : Math.min(1, (abs - t0!) / Math.max(1, t1! - t0!)) };
    }
  }
  const f = Math.max(0, Math.min(1, (abs - dayStart) / Math.max(1, dayEnd - dayStart))) * n;
  const index = Math.min(n - 1, Math.floor(f));
  return { index, progress: Math.min(1, f - index) };
}

/** Readings part-way through a run. Tires heat up fast and then level off, so progress is eased. */
export function liveReadings(run: TireRun, progress: number): Corners<TireReading> {
  const e = 1 - Math.pow(1 - Math.max(0, Math.min(1, progress)), 2);
  const mix = (a: number | null, b: number | null) =>
    progress <= 0 ? a : progress >= 1 ? b : a != null && b != null ? a + (b - a) * e : b ?? a;
  return corners((c): TireReading => {
    const b = run.before[c], a = run.after[c];
    return { psi: mix(b.psi, a.psi), temp: { inner: mix(b.temp.inner, a.temp.inner), mid: mix(b.temp.mid, a.temp.mid), outer: mix(b.temp.outer, a.temp.outer) } };
  });
}

export type TireViewMode = "timeline" | "before" | "after";

/** Read one run at its start, end, or interpolated timeline position. */
export function tireReadings(run: TireRun, progress: number, mode: TireViewMode): Corners<TireReading> {
  if (mode === "before") return run.before;
  if (mode === "after") return run.after;
  return liveReadings(run, progress);
}

export type InsightLevel = "info" | "warn";
export interface Insight { level: InsightLevel; text: string }

const OPPOSITE: Corners<Corner> = { FL: "FR", FR: "FL", RL: "RR", RR: "RL" };

/** Rules of thumb for one tire on one run, in plain words. These are prompts to look closer, not diagnoses. */
export function tireInsights(data: TireData, runIndex: number, corner: Corner): Insight[] {
  const run = data.runs[runIndex];
  if (!run) return [];
  const out: Insight[] = [];
  const a = run.after[corner], b = run.before[corner];

  const spread = innerOuterSpread(a.temp);
  if (spread != null) {
    const s = Math.abs(spread).toFixed(0);
    if (spread > 8) out.push({ level: "warn", text: `Inside is ${s} °C hotter than outside. That usually means too much negative camber, or the inner shoulder is overloaded.` });
    else if (spread < -8) out.push({ level: "warn", text: `Outside is ${s} °C hotter than inside. That usually means too little negative camber, or the outer shoulder is overloaded.` });
    else out.push({ level: "info", text: `Even across the tread (inner minus outer ${spread > 0 ? "+" : ""}${spread.toFixed(0)} °C). Camber looks about right.` });
  }

  const { inner, mid, outer } = a.temp;
  if (inner != null && mid != null && outer != null) {
    const crown = mid - (inner + outer) / 2;
    if (crown > 5) out.push({ level: "warn", text: `Middle is ${crown.toFixed(0)} °C hotter than the edges. Pressure is probably too high.` });
    else if (crown < -5) out.push({ level: "warn", text: `Edges are ${(-crown).toFixed(0)} °C hotter than the middle. Pressure is probably too low.` });
  }

  const rise = delta(b.psi, a.psi);
  if (rise != null && rise > 3) out.push({ level: "warn", text: `Pressure rose ${rise.toFixed(1)} psi over the run. Consider starting lower cold.` });

  const mine = meanTemp(a.temp), other = meanTemp(run.after[OPPOSITE[corner]].temp);
  if (mine != null && other != null && Math.abs(mine - other) > 8) {
    out.push({ level: "info", text: `${mine > other ? "Hotter" : "Cooler"} than the ${OPPOSITE[corner]} tire by ${Math.abs(mine - other).toFixed(0)} °C. Check load transfer, alignment or pressure side to side.` });
  }

  const shore = delta(data.day.shoreStart[corner], data.day.shoreEnd[corner]);
  if (shore != null && shore > 5) out.push({ level: "warn", text: `Rubber hardened ${shore.toFixed(1)} Shore A over the day. Grip falls as it hardens.` });

  const worn = delta(data.day.wearStartMm[corner], data.day.wearEndMm[corner]);
  const others = CORNERS.filter((c) => c !== corner).map((c) => delta(data.day.wearStartMm[c], data.day.wearEndMm[c])).filter((v): v is number => v != null);
  if (worn != null && others.length) {
    const avg = others.reduce((x, y) => x + y, 0) / others.length;
    if (avg > 0 && worn > avg * 1.25) out.push({ level: "warn", text: `Wearing ${(((worn / avg) - 1) * 100).toFixed(0)}% faster than the other three (${worn.toFixed(2)} mm).` });
  }
  return out;
}

/** Colour of a tread temperature as [hue, saturation %, lightness %]: cool blue, through yellow, to hot red. */
export function heatHsl(t: number | null): [number, number, number] {
  if (t == null) return [215, 8, 30];
  const k = Math.max(0, Math.min(1, (t - 25) / 70));
  const hue = k < 0.5 ? 215 - (k / 0.5) * 165 : 50 - ((k - 0.5) / 0.5) * 50;
  return [Math.round(hue), 78, k < 0.5 ? 48 : 48 - (k - 0.5) * 8];
}

/** A small deterministic random stream, so the sample looks the same every time. */
function stream(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const r1 = (n: number) => Math.round(n * 10) / 10;
const r2 = (n: number) => Math.round(n * 100) / 100;

/** Made-up numbers shaped like a real drive day: pressure and temperature climb through each run, fronts work harder,
    rubber hardens a little and wears a fraction of a millimetre. */
export function sampleTireData(runCount = 6): TireData {
  const rnd = stream(2026);
  const jitter = (s: number) => (rnd() - 0.5) * 2 * s;
  const load: Corners<number> = { FL: 1.0, FR: 1.12, RL: 0.82, RR: 0.9 };
  const camberBias: Corners<number> = { FL: 4, FR: 5, RL: 1, RR: 2 };
  const start: Corners<number> = { FL: 11.8, FR: 11.8, RL: 10.6, RR: 10.6 };
  const ambient = 27;

  const runs: TireRun[] = [];
  for (let i = 0; i < runCount; i++) {
    const heat = 0.9 + 0.1 * Math.min(i, 3) + jitter(0.04);
    // Between runs the crew sets cold pressure back to target, and the tread cools to a little above ambient.
    const before = corners((c): TireReading => {
      const mid = ambient + 5 + 1.5 * i + jitter(1.5);
      return { psi: r1(start[c] + jitter(0.2)), temp: { inner: r1(mid + 1.2), mid: r1(mid), outer: r1(mid - 0.6) } };
    });
    const after = corners((c): TireReading => {
      const b = before[c];
      const rise = 2.0 * load[c] * heat + jitter(0.2);
      const mid = (b.temp.mid ?? ambient) + 36 * load[c] * heat + jitter(2);
      return {
        psi: r1((b.psi ?? 11) + rise),
        temp: { inner: r1(mid + camberBias[c] + jitter(1.2)), mid: r1(mid), outer: r1(mid - camberBias[c] * 0.6 + jitter(1.2)) },
      };
    });
    runs.push({ run: i + 1, before, after });
  }
  const shoreStart = corners((c) => r1(63 + (c.startsWith("R") ? 0.6 : 0) + jitter(0.5)));
  const shoreEnd = corners((c) => r1((shoreStart[c] ?? 63) + 2.2 + 1.4 * load[c] + jitter(0.4)));
  const wearStartMm = corners(() => 0);
  const wearEndMm = corners((c) => r2(0.45 * load[c] * (runCount / 6) + 0.1 + Math.abs(jitter(0.05))));
  return { source: "sample", runs, day: { compound: "Hoosier R25B 16x7.5-10", shoreStart, shoreEnd, wearStartMm, wearEndMm } };
}
