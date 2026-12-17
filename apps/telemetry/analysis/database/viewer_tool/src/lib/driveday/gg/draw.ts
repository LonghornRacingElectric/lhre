/* Canvas drawing for the GG scatter. Static layers (grid, points, envelope, markers) are drawn once into an offscreen canvas; the playhead is drawn on top each frame. */

import { ramp, rampSpd, type Palette } from "../draw/palette";
import type { EnvelopePoint, GGMetrics, GGPoint } from "./metrics";

export interface GGView { cx: number; cy: number; zoom: number }
export type ColorBy = "speed" | "lap" | "time";

export interface GGScene {
  points: GGPoint[];
  /** Per-point colour bucket and the bucket colours. */
  bucket: Uint8Array;
  colors: string[];
  envelope: EnvelopePoint[] | null;
  metrics: GGMetrics | null;
  showEnvelope: boolean;
  showMarkers: boolean;
  /** Half range in G at zoom 1. */
  range: number;
  /** Second dataset drawn as hollow marks (compare mode), with its own colour. */
  extra?: { points: GGPoint[]; color: string; envelope: EnvelopePoint[] | null };
}

const LAP_HUES = [212, 28, 146, 330, 52, 184, 270, 8];
export const lapColor = (i: number) => `hsl(${LAP_HUES[i % LAP_HUES.length]} 72% 56%)`;

/** Buckets points by colour so a whole group is drawn with one fillStyle. */
export function colorize(points: GGPoint[], by: ColorBy, lapIndex: (group: number) => number, speedRange?: [number, number]): { bucket: Uint8Array; colors: string[]; legend: { lo: string; hi: string; ramp: (t: number) => string } | null } {
  const bucket = new Uint8Array(points.length);
  if (by === "lap") {
    const ids = [...new Set(points.map((p) => lapIndex(p.group)))].sort((a, b) => a - b);
    points.forEach((p, k) => { bucket[k] = Math.min(255, ids.indexOf(lapIndex(p.group))); });
    return { bucket, colors: ids.map((i) => lapColor(i)), legend: null };
  }
  const N = 32;
  const val = by === "speed" ? (p: GGPoint) => p.speed : (p: GGPoint) => p.tMs;
  const finite = points.map(val).filter(Number.isFinite);
  const lo = speedRange && by === "speed" ? speedRange[0] : finite.length ? finite.reduce((m, v) => (v < m ? v : m), Infinity) : 0;
  const hi = speedRange && by === "speed" ? speedRange[1] : finite.length ? finite.reduce((m, v) => (v > m ? v : m), -Infinity) : 1;
  const f = by === "speed" ? rampSpd : ramp;
  points.forEach((p, k) => { const v = val(p); bucket[k] = Number.isFinite(v) ? Math.max(0, Math.min(N - 1, Math.floor(((v - lo) / (hi - lo || 1)) * N))) : 0; });
  return { bucket, colors: Array.from({ length: N }, (_, i) => f((i + 0.5) / N)), legend: { lo: String(lo), hi: String(hi), ramp: f } };
}

export interface Layout { x0: number; y0: number; pw: number; ph: number; ppg: number; ox: number; oy: number }

/** Plot rectangle and the pixel/G scale. 1 G is the same length on both axes so a friction circle looks like a circle. */
export function layoutFor(w: number, h: number, view: GGView, range: number): Layout {
  const ml = 54, mb = 38, mt = 8, mr = 10;
  const pw = Math.max(10, w - ml - mr), ph = Math.max(10, h - mt - mb);
  const ppg = (Math.min(pw, ph) / (2 * range)) * view.zoom;
  return { x0: ml, y0: mt, pw, ph, ppg, ox: ml + pw / 2 - view.cx * ppg, oy: mt + ph / 2 + view.cy * ppg };
}
/** Longitudinal G is up (acceleration) and down (braking); lateral G is left (left turn, positive) and right (right turn, negative). */
export const toPx = (L: Layout, long: number, lat: number): [number, number] => [L.ox - lat * L.ppg, L.oy - long * L.ppg];

function niceStep(span: number): number {
  const raw = span / 8;
  const p = Math.pow(10, Math.floor(Math.log10(raw)));
  const m = raw / p;
  return (m < 1.5 ? 1 : m < 3.5 ? 2 : m < 7.5 ? 5 : 10) * p;
}

/** Radius of the static limit circle, in G. */
export const GG_CIRCLE_G = 1.5;

export function drawStatic(g: CanvasRenderingContext2D, w: number, h: number, pal: Palette, scene: GGScene, view: GGView, atSensor: boolean) {
  const L = layoutFor(w, h, view, scene.range);
  g.save();
  g.beginPath(); g.rect(L.x0, L.y0, L.pw, L.ph); g.clip();
  g.fillStyle = pal.panel; g.fillRect(L.x0, L.y0, L.pw, L.ph);

  /* grid */
  const gxLo = (L.x0 - L.ox) / L.ppg, gxHi = (L.x0 + L.pw - L.ox) / L.ppg;
  const gyHi = (L.oy - L.y0) / L.ppg, gyLo = (L.oy - L.y0 - L.ph) / L.ppg;
  const step = niceStep(Math.max(gxHi - gxLo, gyHi - gyLo));
  g.lineWidth = 1; g.strokeStyle = pal.line; g.globalAlpha = 0.55;
  g.beginPath();
  for (let v = Math.ceil(gxLo / step) * step; v <= gxHi; v += step) { const x = L.ox + v * L.ppg; g.moveTo(Math.round(x) + 0.5, L.y0); g.lineTo(Math.round(x) + 0.5, L.y0 + L.ph); }
  for (let v = Math.ceil(gyLo / step) * step; v <= gyHi; v += step) { const y = L.oy - v * L.ppg; g.moveTo(L.x0, Math.round(y) + 0.5); g.lineTo(L.x0 + L.pw, Math.round(y) + 0.5); }
  g.stroke();
  /* reference rings every 0.5 g */
  g.globalAlpha = 0.5; g.setLineDash([3, 4]);
  for (let r = 0.5; r <= 4; r += 0.5) { const [cx, cy] = toPx(L, 0, 0); g.beginPath(); g.arc(cx, cy, r * L.ppg, 0, Math.PI * 2); g.stroke(); }
  g.setLineDash([]);
  /* axes through the origin */
  g.globalAlpha = 1; g.strokeStyle = pal.mute; g.lineWidth = 1.25;
  const [ox, oy] = toPx(L, 0, 0);
  g.beginPath(); g.moveTo(L.x0, Math.round(oy) + 0.5); g.lineTo(L.x0 + L.pw, Math.round(oy) + 0.5); g.moveTo(Math.round(ox) + 0.5, L.y0); g.lineTo(Math.round(ox) + 0.5, L.y0 + L.ph); g.stroke();

  /* the limit circle: one static circle of fixed radius, like a classic GG plot */
  const ring = (radiusG: number, color: string, dash: number[], fill: boolean) => {
    if (!(radiusG > 0)) return;
    const [cx, cy] = toPx(L, 0, 0);
    g.beginPath(); g.arc(cx, cy, radiusG * L.ppg, 0, Math.PI * 2);
    if (fill) { g.fillStyle = color; g.globalAlpha = 0.07; g.fill(); }
    g.globalAlpha = 1; g.strokeStyle = color; g.lineWidth = 2; g.setLineDash(dash); g.stroke(); g.setLineDash([]);
  };
  if (scene.showEnvelope) {
    ring(GG_CIRCLE_G, pal.ink, [], true);
  }

  /* extremes */
  if (scene.showMarkers && scene.metrics) {
    const m = scene.metrics;
    const marks: [string, { gx: number; gy: number; value: number } | null][] = [["Accel", m.maxAccelG], ["Brake", m.maxBrakeG], ["Left", m.maxLeftG], ["Right", m.maxRightG], ["Max", m.maxResultantG]];
    g.font = "600 10px " + pal.fMono; g.textBaseline = "middle";
    for (const [name, e] of marks) {
      if (!e) continue;
      const [x, y] = toPx(L, e.gx, e.gy);
      g.strokeStyle = pal.ink; g.fillStyle = pal.bg; g.lineWidth = 1.5;
      g.beginPath(); g.moveTo(x, y - 5); g.lineTo(x + 5, y); g.lineTo(x, y + 5); g.lineTo(x - 5, y); g.closePath(); g.fill(); g.stroke();
      const label = name + " " + e.value.toFixed(2);
      const tw = g.measureText(label).width + 8;
      const lx = x + 8 + tw > L.x0 + L.pw ? x - 8 - tw : x + 8;
      g.fillStyle = pal.bg; g.globalAlpha = 0.85; g.fillRect(lx, y - 8, tw, 16); g.globalAlpha = 1;
      g.fillStyle = pal.ink; g.fillText(label, lx + 4, y);
    }
  }
  g.restore();

  /* frame and tick labels */
  g.strokeStyle = pal.line; g.lineWidth = 1; g.strokeRect(L.x0 + 0.5, L.y0 + 0.5, L.pw - 1, L.ph - 1);
  g.fillStyle = pal.mute; g.font = "10px " + pal.fMono;
  g.textAlign = "center"; g.textBaseline = "top";
  for (let v = Math.ceil(gxLo / step) * step; v <= gxHi; v += step) { const x = L.ox + v * L.ppg; if (x > L.x0 + 8 && x < L.x0 + L.pw - 8) g.fillText(fmtTick(Math.abs(v), step), x, L.y0 + L.ph + 4); }
  g.textAlign = "right"; g.textBaseline = "middle";
  for (let v = Math.ceil(gyLo / step) * step; v <= gyHi; v += step) { const y = L.oy - v * L.ppg; if (y > L.y0 + 6 && y < L.y0 + L.ph - 6) g.fillText(fmtTick(Math.abs(v), step), L.x0 - 4, y); }
  g.fillStyle = pal.ink; g.globalAlpha = 0.75; g.font = "600 10px " + pal.fBody;
  g.textAlign = "center"; g.textBaseline = "top"; g.fillText("Acceleration", L.x0 + L.pw / 2, L.y0 + 5);
  g.textBaseline = "bottom"; g.fillText("Braking", L.x0 + L.pw / 2, L.y0 + L.ph - 5);
  g.textBaseline = "middle"; g.textAlign = "left"; g.fillText("◀ Left", L.x0 + 6, L.y0 + L.ph / 2 - 9);
  g.textAlign = "right"; g.fillText("Right ▶", L.x0 + L.pw - 6, L.y0 + L.ph / 2 - 9);
  g.globalAlpha = 1;
  /* axis titles, outside the ticks */
  g.fillStyle = pal.mute; g.font = "600 10px " + pal.fBody; g.textBaseline = "middle"; g.textAlign = "center";
  g.fillText("Lateral acceleration (g): left ◀ ▶ right", L.x0 + L.pw / 2, L.y0 + L.ph + 28);
  g.save(); g.translate(11, L.y0 + L.ph / 2); g.rotate(-Math.PI / 2); g.fillText("Longitudinal acceleration (g): braking ◀ ▶ accelerating", 0, 0); g.restore();
  const nPts = scene.points.length + (scene.extra?.points.length ?? 0);
  if (!nPts) { g.fillStyle = pal.ink; g.font = "600 12px " + pal.fBody; g.textAlign = "center"; g.fillText("No valid samples for these laps. See the status below.", L.x0 + L.pw / 2, L.y0 + L.ph / 2 - 40); }
}

const fmtTick = (v: number, step: number) => (Math.abs(v) < 1e-9 ? "0" : v.toFixed(step < 0.1 ? 2 : step < 1 ? 1 : 0));

/** The playhead: where the car is on the diagram right now. */
export function drawPlayhead(g: CanvasRenderingContext2D, w: number, h: number, pal: Palette, scene: GGScene, view: GGView, pt: { gx: number; gy: number; speed: number } | null, speedLabel: string) {
  if (!pt) return;
  const L = layoutFor(w, h, view, scene.range);
  const [x, y] = toPx(L, pt.gx, pt.gy);
  if (x < L.x0 || x > L.x0 + L.pw || y < L.y0 || y > L.y0 + L.ph) return;
  g.save();
  g.beginPath(); g.rect(L.x0, L.y0, L.pw, L.ph); g.clip();
  g.globalAlpha = 1; g.fillStyle = pal.bg; g.beginPath(); g.arc(x, y, 6, 0, Math.PI * 2); g.fill();
  g.strokeStyle = pal.red; g.lineWidth = 2.5; g.stroke();
  g.fillStyle = pal.red; g.beginPath(); g.arc(x, y, 2.4, 0, Math.PI * 2); g.fill();
  g.restore();
  g.font = "600 11px " + pal.fMono; g.textAlign = "left"; g.textBaseline = "top";
  const txt = `Gx ${pt.gx >= 0 ? "+" : ""}${pt.gx.toFixed(2)}   Gy ${pt.gy >= 0 ? "+" : ""}${pt.gy.toFixed(2)}   ${Math.hypot(pt.gx, pt.gy).toFixed(2)} g   ${speedLabel}`;
  const tw = g.measureText(txt).width + 10;
  g.fillStyle = pal.bg; g.globalAlpha = 0.88; g.fillRect(L.x0 + L.pw - tw - 4, L.y0 + 4, tw, 18); g.globalAlpha = 1;
  g.fillStyle = pal.ink; g.fillText(txt, L.x0 + L.pw - tw + 1, L.y0 + 8);
}


/** The path through the diagram so far: G values in lap order, drawn up to the playhead. Breaks at invalid samples. */
export function drawTrail(g: CanvasRenderingContext2D, w: number, h: number, scene: GGScene, view: GGView, gx: ArrayLike<number>, gy: ArrayLike<number>, valid: ArrayLike<boolean>, from: number, to: number, color: string, style: { width: number; alpha: number; dashed?: boolean } = { width: 1.25, alpha: 0.45 }, end?: [number, number] | null) {
  const L = layoutFor(w, h, view, scene.range);
  g.save();
  g.beginPath(); g.rect(L.x0, L.y0, L.pw, L.ph); g.clip();
  g.strokeStyle = color; g.lineWidth = style.width; g.globalAlpha = style.alpha; g.lineJoin = "round"; g.lineCap = "round";
  if (style.dashed) g.setLineDash([6, 4]);
  g.beginPath();
  let pen = false;
  for (let i = from; i <= to; i++) {
    if (!valid[i] || !Number.isFinite(gx[i]) || !Number.isFinite(gy[i])) { pen = false; continue; }
    const [x, y] = toPx(L, gx[i], gy[i]);
    if (pen) g.lineTo(x, y); else { g.moveTo(x, y); pen = true; }
  }
  // finish at the live point, between samples, so the line and the dot move together every frame
  if (end && pen) { const [x, y] = toPx(L, end[0], end[1]); g.lineTo(x, y); }
  g.stroke();
  g.restore();
}

export interface SpeedSeries { u: ArrayLike<number>; v: ArrayLike<number>; color: string; dashed?: boolean; label: string }

/** Speed against lap distance. Each series is drawn only up to `upto` (metres), so the line grows as the lap is driven. */
export function drawSpeedPlot(g: CanvasRenderingContext2D, w: number, h: number, pal: Palette, series: SpeedSeries[], upto: number, length: number, vmax: number, unit: string) {
  const ml = 54, mb = 34, mt = 8, mr = 10;
  const x0 = ml, y0 = mt, pw = Math.max(10, w - ml - mr), ph = Math.max(10, h - mt - mb);
  g.fillStyle = pal.panel; g.fillRect(x0, y0, pw, ph);
  const step = niceStep(vmax);
  const top = Math.ceil(vmax / step) * step || 1;
  const X = (u: number) => x0 + (u / (length || 1)) * pw, Y = (v: number) => y0 + ph - (v / top) * ph;
  g.lineWidth = 1; g.strokeStyle = pal.line; g.globalAlpha = 0.55; g.beginPath();
  for (let v = 0; v <= top + 1e-9; v += step) { g.moveTo(x0, Math.round(Y(v)) + 0.5); g.lineTo(x0 + pw, Math.round(Y(v)) + 0.5); }
  g.stroke(); g.globalAlpha = 1;
  g.fillStyle = pal.mute; g.font = "10px " + pal.fMono; g.textAlign = "right"; g.textBaseline = "middle";
  for (let v = 0; v <= top + 1e-9; v += step) g.fillText(String(Math.round(v)), x0 - 4, Y(v));
  g.textAlign = "center"; g.textBaseline = "top";
  for (const f of [0, 0.5, 1]) g.fillText(Math.round(f * length) + " m", x0 + f * pw, y0 + ph + 4);
  g.save(); g.beginPath(); g.rect(x0, y0, pw, ph); g.clip();
  for (const s of series) {
    g.strokeStyle = s.color; g.lineWidth = 2; g.setLineDash(s.dashed ? [5, 3] : []);
    g.beginPath();
    let last: [number, number] | null = null;
    let i = 0;
    for (; i < s.u.length && s.u[i] <= upto; i++) {
      if (!Number.isFinite(s.v[i])) continue;
      const x = X(s.u[i]), y = Y(s.v[i]);
      if (last) g.lineTo(x, y); else g.moveTo(x, y);
      last = [x, y];
    }
    // end exactly at the playhead, interpolated between samples, so the line grows every frame rather than every sample
    if (last && i > 0 && i < s.u.length && Number.isFinite(s.v[i]) && Number.isFinite(s.v[i - 1]) && s.u[i] > s.u[i - 1] && upto > s.u[i - 1]) {
      const f = (upto - s.u[i - 1]) / (s.u[i] - s.u[i - 1]);
      last = [X(upto), Y(s.v[i - 1] + (s.v[i] - s.v[i - 1]) * f)];
      g.lineTo(last[0], last[1]);
    }
    g.stroke(); g.setLineDash([]);
    if (last) { g.fillStyle = s.color; g.beginPath(); g.arc(last[0], last[1], 3.2, 0, Math.PI * 2); g.fill(); }
  }
  g.restore();
  g.strokeStyle = pal.line; g.strokeRect(x0 + 0.5, y0 + 0.5, pw - 1, ph - 1);
  g.fillStyle = pal.mute; g.font = "600 10px " + pal.fBody; g.textBaseline = "middle"; g.textAlign = "center";
  g.fillText("Lap distance (m)", x0 + pw / 2, y0 + ph + 26);
  g.save(); g.translate(11, y0 + ph / 2); g.rotate(-Math.PI / 2); g.fillText("Speed (" + unit + ")", 0, 0); g.restore();
}
