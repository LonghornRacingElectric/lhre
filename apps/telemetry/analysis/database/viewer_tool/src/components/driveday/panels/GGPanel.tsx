"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { MPH } from "@/lib/driveday/format";
import { interp } from "@/lib/driveday/math";
import { lsGet, lsSet, runLabel, runStore } from "@/lib/driveday/storage";
import { palette, setupCanvas } from "@/lib/driveday/draw/palette";
import { cvS, sU } from "@/lib/driveday/units";
import { prepareLap } from "@/lib/driveday/session";
import { rebuildRun } from "@/lib/driveday/rebuild";
import { sameRoute } from "@/lib/driveday/comparison";
import type { Lap, RunListEntry } from "@/lib/driveday/types";
import { GG_CIRCLE_G, drawPlayhead, drawSpeedPlot, drawStatic, drawTrail, layoutFor, toPx, type GGScene, type GGView } from "@/lib/driveday/gg/draw";
import {
  DEFAULT_GG_CONFIG, STANDARD_GRAVITY, computeGG, ggFromChannels, frictionEnvelope, ggMetrics, lapsToGGInput, leverArm, matFromQuat, mountFromAxes, parseGGConfig, quatFromMat,
  validPoints, withConfig, type GGConfig, type GGMetrics, type GGPoint, type GGResult, type MountEstimate, type Provenance, type Vec3,
} from "@/lib/driveday/gg";
import { usePainter, usePlayer, useUi } from "../context";
import { Field } from "./Tile";

const A_COLOR = "#3fa0ff", B_COLOR = "#ff9a3d";
const A_TRACE = { width: 2.2, alpha: 0.85 }, B_TRACE = { width: 2.2, alpha: 0.95, dashed: true };
const AXES: { label: string; v: Vec3 }[] = [
  { label: "+X", v: [1, 0, 0] }, { label: "−X", v: [-1, 0, 0] }, { label: "+Y", v: [0, 1, 0] },
  { label: "−Y", v: [0, -1, 0] }, { label: "+Z", v: [0, 0, 1] }, { label: "−Z", v: [0, 0, -1] },
];
const axisIndex = (v: Vec3) => {
  let best = 0, score = -Infinity;
  AXES.forEach((a, i) => { const s = a.v[0] * v[0] + a.v[1] * v[1] + a.v[2] * v[2]; if (s > score) { score = s; best = i; } });
  return best;
};

interface UiState { source: "imu" | "gps"; trace: "off" | "live" | "static" }
const UI_DEFAULT: UiState = { source: "imu", trace: "live" };

const f2 = (v: number | null | undefined) => (v == null || !Number.isFinite(v) ? "—" : v.toFixed(2));

/** Index of the sample at or just before time t (ascending array). */
function indexAt(T: ArrayLike<number>, t: number, lo = 0, hi = T.length - 1): number {
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (T[mid] <= t) lo = mid; else hi = mid - 1; }
  return lo;
}

/** Longitudinal vs lateral acceleration: the friction envelope, the path driven so far, and speed by distance. Details sit below. */
export function GGPanel() {
  const p = usePlayer();
  const uiVer = useUi(p);
  const [cfg, setCfgState] = useState<GGConfig>(() => parseGGConfig(lsGet<unknown>("gg-config", null)));
  const [ui, setUiState] = useState<UiState>(() => ({ ...UI_DEFAULT, ...lsGet<Partial<UiState>>("gg-ui", {}) }));
  const [lapA, setLapA] = useState(-1); // -1 = all laps
  const [cmpRun, setCmpRun] = useState(""); // "" none, "this" this run, otherwise a stored run id
  const [cmpLap, setCmpLap] = useState(0);
  const [runs, setRuns] = useState<RunListEntry[]>([]);
  const [other, setOther] = useState<{ id: string; laps: Lap[]; driver: string; sync: boolean } | null>(null);
  const [resetKey, setResetKey] = useState(0);
  const setCfg = (patch: Parameters<typeof withConfig>[1]) => setCfgState((c) => { const n = withConfig(c, patch); lsSet("gg-config", n); return n; });
  const setUi = (patch: Partial<UiState>) => setUiState((u) => { const n = { ...u, ...patch }; lsSet("gg-ui", n); return n; });

  /* ---- data ---- */
  const laps = useMemo(() => p.laps.filter((l) => l.kind === "lap"), [p.session]); // eslint-disable-line react-hooks/exhaustive-deps
  const input = useMemo(() => lapsToGGInput(laps, cfg.filter.maxGapMs), [laps, cfg.filter.maxGapMs]);
  // Without accelerometer data the GPS G channels are used; with it, either can be chosen.
  const source: "imu" | "gps" = input && ui.source === "imu" ? "imu" : "gps";
  const res = useMemo(() => {
    if (source === "imu" && input) return computeGG(input, cfg);
    return laps.length ? ggFromChannels(laps, cfg) : null;
  }, [source, input, laps, cfg]);
  const ranges = useMemo(() => {
    const m = new Map<number, [number, number]>();
    if (!res) return m;
    res.group.forEach((g, i) => { const r = m.get(g); if (r) r[1] = i + 1; else m.set(g, [i, i + 1]); });
    return m;
  }, [res]);

  /* other runs on this route, for comparing drivers and runs */
  useEffect(() => {
    let alive = true;
    void runStore.list().then((list) => { if (alive) setRuns(list.filter((r) => r.id !== p.session.D.meta.sessId)); });
    return () => { alive = false; };
  }, [p]);
  useEffect(() => {
    let alive = true;
    setOther(null);
    if (cmpRun && cmpRun !== "this") {
      void runStore.get(cmpRun).then((d) => {
        if (!alive || !d) return;
        const rb = rebuildRun(d);
        setOther({ id: cmpRun, sync: sameRoute(p.session.D, d), driver: rb.meta.driver || rb.meta.name || "Other run", laps: rb.laps.filter((l) => l.kind === "lap").map((l) => prepareLap(l, p.session.brkMax, p.session.brkrMax)) });
      });
    }
    return () => { alive = false; };
  }, [cmpRun, p]);

  const a = lapA >= laps.length ? -1 : lapA;
  const cmpLaps: Lap[] = cmpRun === "this" ? laps : other?.laps ?? [];
  const cmpIdx = Math.min(cmpLap, Math.max(0, cmpLaps.length - 1));
  const lapB: Lap | null = cmpRun && cmpLaps.length ? cmpLaps[cmpIdx] : null;
  const syncB = cmpRun === "this" || !!other?.sync;
  const labelB = lapB ? (cmpRun === "this" ? "" : other?.driver + " · ") + lapB.name : "";
  const resB = useMemo<GGResult | null>(() => {
    if (!lapB) return null;
    if (source === "imu") { const inB = lapsToGGInput([lapB], cfg.filter.maxGapMs); if (inB) return computeGG(inB, cfg); }
    return ggFromChannels([lapB], cfg);
  }, [lapB, source, cfg]);
  const bSource: "imu" | "gps" = source === "imu" && resB && resB.mount.quality.samples > 0 ? "imu" : "gps";

  const groupSet = useMemo(() => (a >= 0 ? new Set([a]) : undefined), [a]);
  const pointsA = useMemo(() => (res ? validPoints(res, groupSet) : []), [res, groupSet]);
  const pointsB = useMemo(() => (resB ? validPoints(resB) : []), [resB]);
  const metricsA = useMemo(() => ggMetrics(pointsA), [pointsA]);
  const metricsB = useMemo(() => (resB ? ggMetrics(pointsB) : null), [resB, pointsB]);

  /* ---- scene for the canvas ---- */
  const sceneId = useRef(0);
  const scene = useMemo<GGScene>(() => {
    sceneId.current++;
    let peak = 0;
    for (const q of [...pointsA, ...pointsB]) peak = Math.max(peak, Math.hypot(q.gx, q.gy));
    const range = Math.max(GG_CIRCLE_G + 0.1, Math.ceil(peak * 1.05 * 10) / 10); // always shows the whole circle, with room for labels
    return {
      points: pointsA, bucket: new Uint8Array(0), colors: [],
      envelope: frictionEnvelope(pointsA), metrics: metricsA, showEnvelope: true, showMarkers: false, range,
      extra: pointsB.length ? { points: pointsB, color: B_COLOR, envelope: frictionEnvelope(pointsB) } : undefined,
    };
  }, [pointsA, pointsB, metricsA, ui.trace, res, resB, a]);
  const vmax = useMemo(() => {
    let m = 1;
    for (const l of [...laps, ...(lapB ? [lapB] : [])]) for (const q of l.pts) if (q[2] > m) m = q[2];
    return cvS(p.units, m * MPH);
  }, [laps, lapB, p.units]);

  /* ---- canvases ---- */
  const viewRef = useRef<GGView>({ cx: 0, cy: 0, zoom: 1 });
  const viewVer = useRef(0);
  const st = useRef({ syncB, trace: ui.trace, a, scene, res, resB, laps, lapB, ranges, units: p.units, uiVer, vmax, labelB });
  st.current = { syncB, trace: ui.trace, a, scene, res, resB, laps, lapB, ranges, units: p.units, uiVer, vmax, labelB };
  const cache = useRef<{ key: string; off: HTMLCanvasElement | null }>({ key: "", off: null });

  /** Where the playing lap is: its sample range, the playhead index, and the distance driven. */
  const playing = () => {
    const cur = st.current;
    const { L, rel } = p.curState();
    const li = cur.laps.indexOf(L);
    return { L, rel, li, range: cur.ranges.get(li), u: Math.max(0, interp(L.ch.t, L.ch.u, rel)) };
  };

  const canvasRef = usePainter(p, "gg", (c) => {
    const s = setupCanvas(c);
    if (!s) return;
    const { g, w, h } = s;
    const cur = st.current, pal = palette(), dpr = window.devicePixelRatio || 1;
    const key = `${Math.round(w)}x${Math.round(h)}@${dpr}|${sceneId.current}|${viewVer.current}|${cur.uiVer}`;
    if (cache.current.key !== key || !cache.current.off) {
      const off = cache.current.off ?? document.createElement("canvas");
      off.width = Math.round(w * dpr); off.height = Math.round(h * dpr);
      const og = off.getContext("2d")!;
      og.setTransform(dpr, 0, 0, dpr, 0, 0);
      og.clearRect(0, 0, w, h);
      drawStatic(og, w, h, pal, cur.scene, viewRef.current, false);
      if (cur.trace === "static") {
        if (cur.res) for (const rg of (cur.a >= 0 ? [cur.ranges.get(cur.a)] : [...cur.ranges.values()])) if (rg) drawTrail(og, w, h, cur.scene, viewRef.current, cur.res.gx, cur.res.gy, cur.res.valid, rg[0], rg[1] - 1, A_COLOR, A_TRACE);
        if (cur.resB) drawTrail(og, w, h, cur.scene, viewRef.current, cur.resB.gx, cur.resB.gy, cur.resB.valid, 0, cur.resB.n - 1, B_COLOR, B_TRACE);
      }
      cache.current = { key, off };
    }
    g.drawImage(cache.current.off!, 0, 0, w, h);
    const { L, rel, range, u } = playing();
    if (!cur.res || !range) return;
    const T = cur.res.tMs, t = L.t0 + rel;
    const k = indexAt(T, t, range[0], range[1] - 1);
    // the live point, interpolated between samples so the dot and its trace move every frame
    const k2 = Math.min(range[1] - 1, k + 1), span = T[k2] - T[k], f = span > 0 ? Math.min(1, Math.max(0, (t - T[k]) / span)) : 0;
    const live = cur.res.valid[k] && cur.res.valid[k2]
      ? { gx: cur.res.gx[k] + (cur.res.gx[k2] - cur.res.gx[k]) * f, gy: cur.res.gy[k] + (cur.res.gy[k2] - cur.res.gy[k]) * f, speed: cur.res.speed[k] } : null;
    if (cur.trace === "live") drawTrail(g, w, h, cur.scene, viewRef.current, cur.res.gx, cur.res.gy, cur.res.valid, range[0], k, A_COLOR, A_TRACE, live ? [live.gx, live.gy] : null);
    if (live) drawPlayhead(g, w, h, pal, cur.scene, viewRef.current, live, `${cvS(cur.units, live.speed * MPH).toFixed(0)} ${sU(cur.units)}`);
    // the comparison lap, at the same distance round the track
    if (cur.lapB && cur.resB && (!cur.syncB || u <= cur.lapB.ch.u[cur.lapB.ch.u.length - 1])) {
      // same distance round the track when the route matches, otherwise the same time into the lap
      const tb = cur.lapB.t0 + (cur.syncB ? interp(cur.lapB.ch.u, cur.lapB.ch.t, u) : Math.min(rel, cur.lapB.dur)), TB = cur.resB.tMs;
      const kb = indexAt(TB, tb), kb2 = Math.min(cur.resB.n - 1, kb + 1), sb = TB[kb2] - TB[kb], fb = sb > 0 ? Math.min(1, Math.max(0, (tb - TB[kb]) / sb)) : 0;
      const bx = cur.resB.gx[kb] + (cur.resB.gx[kb2] - cur.resB.gx[kb]) * fb, by = cur.resB.gy[kb] + (cur.resB.gy[kb2] - cur.resB.gy[kb]) * fb;
      const bOk = cur.resB.valid[kb] && cur.resB.valid[kb2];
      if (cur.trace === "live") drawTrail(g, w, h, cur.scene, viewRef.current, cur.resB.gx, cur.resB.gy, cur.resB.valid, 0, kb, B_COLOR, B_TRACE, bOk ? [bx, by] : null);
      if (bOk) {
        const [x, y] = toPx(layoutFor(w, h, viewRef.current, cur.scene.range), bx, by);
        g.fillStyle = pal.bg; g.beginPath(); g.arc(x, y, 5, 0, Math.PI * 2); g.fill();
        g.strokeStyle = B_COLOR; g.lineWidth = 2; g.beginPath(); g.arc(x, y, 4, 0, Math.PI * 2); g.stroke();
      }
    }
  }, true);

  const speedRef = usePainter(p, "gg-speed", (c) => {
    const s = setupCanvas(c);
    if (!s) return;
    const { g, w, h } = s;
    const cur = st.current, pal = palette();
    const { L, u } = playing();
    const conv = (l: Lap) => Array.from(l.pts, (q) => cvS(cur.units, q[2] * MPH));
    const series = [{ u: L.ch.u, v: conv(L), color: A_COLOR, label: L.name }];
    if (cur.lapB) series.push({ u: cur.lapB.ch.u, v: conv(cur.lapB), color: B_COLOR, dashed: true, label: cur.labelB } as typeof series[number]);
    drawSpeedPlot(g, w, h, pal, series, u, p.RL, cur.vmax, sU(cur.units));
  }, true);

  /* zoom and pan on the GG plot */
  useEffect(() => {
    const c = canvasRef.current;
    if (!c) return;
    let drag: { x: number; y: number } | null = null;
    const layout = () => { const r = c.getBoundingClientRect(); return { r, L: layoutFor(r.width, r.height, viewRef.current, st.current.scene.range) }; };
    const touch = () => { viewVer.current++; p.schedule(true); };
    // Zoom stays between the full view and 12x; pan stays inside the plotted range so the data can't be dragged out of sight.
    const clamp = (v: GGView): GGView => {
      const z = Math.max(1, Math.min(12, v.zoom)), lim = st.current.scene.range * (1 - 1 / z);
      return { zoom: z, cx: Math.max(-lim, Math.min(lim, v.cx)), cy: Math.max(-lim, Math.min(lim, v.cy)) };
    };
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      const { r, L } = layout();
      const mx = e.clientX - r.left, my = e.clientY - r.top;
      const gx = (mx - L.ox) / L.ppg, gy = (L.oy - my) / L.ppg;
      const v = viewRef.current;
      const z = Math.max(1, Math.min(12, v.zoom * Math.exp(-e.deltaY * 0.0015)));
      const next = layoutFor(r.width, r.height, { ...v, zoom: z }, st.current.scene.range);
      // keep the G value under the pointer where it was
      viewRef.current = clamp({ zoom: z, cx: v.cx + ((mx - next.ox) / next.ppg - gx), cy: v.cy - ((next.oy - my) / next.ppg - gy) });
      touch();
    };
    const down = (e: PointerEvent) => { drag = { x: e.clientX, y: e.clientY }; c.setPointerCapture(e.pointerId); c.style.cursor = "grabbing"; };
    const move = (e: PointerEvent) => {
      if (!drag) return;
      const { L } = layout();
      viewRef.current = clamp({ ...viewRef.current, cx: viewRef.current.cx - (e.clientX - drag.x) / L.ppg, cy: viewRef.current.cy + (e.clientY - drag.y) / L.ppg });
      drag = { x: e.clientX, y: e.clientY };
      touch();
    };
    const up = () => { drag = null; c.style.cursor = "grab"; };
    const dbl = () => { viewRef.current = { cx: 0, cy: 0, zoom: 1 }; touch(); };
    c.addEventListener("wheel", wheel, { passive: false });
    c.addEventListener("pointerdown", down); c.addEventListener("pointermove", move);
    c.addEventListener("pointerup", up); c.addEventListener("pointercancel", up); c.addEventListener("dblclick", dbl);
    return () => {
      c.removeEventListener("wheel", wheel); c.removeEventListener("pointerdown", down); c.removeEventListener("pointermove", move);
      c.removeEventListener("pointerup", up); c.removeEventListener("pointercancel", up); c.removeEventListener("dblclick", dbl);
    };
  }, [canvasRef, p]);
  useEffect(() => { viewVer.current++; p.schedule(true); }, [scene, uiVer, lapB, p]);

  /* ---- readouts ---- */
  const dataHz = useMemo(() => {
    if (!res) return null;
    const d: number[] = [];
    for (let i = 1; i < res.n; i++) { const dt = res.tMs[i] - res.tMs[i - 1]; if (dt > 0 && dt <= 400) d.push(dt); }
    d.sort((x, y) => x - y);
    return d.length ? 1000 / d[d.length >> 1] : null;
  }, [res]);
  const hasGyro = source === "imu" && !!input?.gyro;
  const speedFmt = (v: number | null) => (v == null ? "—" : cvS(p.units, v * MPH).toFixed(1) + " " + sU(p.units));

  if (!laps.length) return <p className="empty">This run has no timed laps.</p>;
  if (!res) return <p className="empty">This run has no usable GPS track, so a GG diagram cannot be built from it.</p>;

  const metricRows: [string, (m: GGMetrics) => string][] = [
    ["Max acceleration", (m) => f2(m.maxAccelG?.value) + " g"],
    ["Max braking", (m) => f2(m.maxBrakeG?.value) + " g"],
    ["Max left", (m) => f2(m.maxLeftG?.value) + " g"],
    ["Max right", (m) => f2(m.maxRightG?.value) + " g"],
    ["Max resultant", (m) => f2(m.maxResultantG?.value) + " g"],
    ["Average speed", (m) => speedFmt(m.avgSpeedMps)],
    ["Max speed", (m) => speedFmt(m.maxSpeedMps)],
  ];

  return (
    <div className="gg">
      <div className="gg-bar">
        <span className="seg" role="group" aria-label="Source">
          <button type="button" aria-pressed={source === "imu"} disabled={!input} onClick={() => setUi({ source: "imu" })} title={input ? "LocusLock accelerometer, with gravity removed and the lever-arm correction to the CG" : "This run has no accelerometer data. Reload the drive day from the database to bring it in."}>Accel</button>
          <button type="button" aria-pressed={source === "gps"} onClick={() => setUi({ source: "gps" })} title="The longitudinal and lateral G LAPDOG derives from the GPS track. Needs no accelerometer; at the antenna, not corrected to the CG.">GPS G</button>
        </span>
        <select value={a} onChange={(e) => setLapA(Number(e.target.value))} aria-label="Laps shown" style={{ borderColor: A_COLOR }}>
          <option value={-1}>All laps</option>
          {laps.map((l, i) => <option key={i} value={i}>{l.name}</option>)}
        </select>
        <span className="gg-vs">vs</span>
        <select value={cmpRun} onChange={(e) => { setCmpRun(e.target.value); setCmpLap(0); }} aria-label="Compare against" style={cmpRun ? { borderColor: B_COLOR } : undefined}>
          <option value="">No comparison</option>
          <option value="this">This run</option>
          {runs.map((r) => <option key={r.id} value={r.id}>{runLabel(r)}</option>)}
        </select>
        {cmpRun && cmpLaps.length ? (
          <select value={cmpIdx} onChange={(e) => setCmpLap(Number(e.target.value))} aria-label="Comparison lap" style={{ borderColor: B_COLOR }}>
            {cmpLaps.map((l, i) => <option key={i} value={i}>{l.name}</option>)}
          </select>
        ) : null}
        <select value={ui.trace} onChange={(e) => setUi({ trace: e.target.value as UiState["trace"] })} aria-label="Path trace" title="A faint line along the path the point has taken">
          <option value="off">No trace</option><option value="live">Live trace</option><option value="static">Full trace</option>
        </select>
        <button type="button" className="btn" onClick={() => { viewRef.current = { cx: 0, cy: 0, zoom: 1 }; viewVer.current++; p.schedule(true); }} title="Reset zoom and pan (or double-click the plot)">Reset</button>
      </div>

      <div className="gg-plots">
      <div className="gg-plot">
        <canvas ref={canvasRef} className="gg-canvas" role="img" aria-label="GG diagram: longitudinal against lateral acceleration" style={{ cursor: "grab", touchAction: "none" }} />
        <div className="gg-legend gg-key"><b style={{ color: A_COLOR }}>● {p.curState().L.name}</b>{lapB ? <b style={{ color: B_COLOR }}>○ {labelB}</b> : null}<span>◯ {GG_CIRCLE_G} g</span></div>
      </div>
      <div className="gg-plot gg-speed-plot">
        <canvas ref={speedRef} className="gg-speed" role="img" aria-label="Speed by lap distance, drawn up to the playhead" />
      </div>
      </div>

      <div className="gg-details">
        <table className="gg-metrics">
          <thead><tr><th>At the CG</th><th style={{ color: A_COLOR }}>{a >= 0 ? laps[a].name : "All laps"}</th>{metricsB ? <th style={{ color: B_COLOR }}>{labelB}</th> : null}</tr></thead>
          <tbody>
            {metricRows.map(([label, fmt]) => <tr key={label}><th>{label}</th><td>{fmt(metricsA)}</td>{metricsB ? <td>{fmt(metricsB)}</td> : null}</tr>)}
            <tr><th>Samples</th><td>{metricsA.samples}</td>{metricsB ? <td>{metricsB.samples}</td> : null}</tr>
          </tbody>
        </table>
        <p className="gg-sign">Gx positive = accelerating, negative = braking. Gy positive = left, negative = right. Valid samples only: moving faster than {cfg.validity.minSpeedMps} m/s, with finite data and no glitches.</p>
        <div className="gg-status">
          <div><b>{res.stats.valid}</b> of {res.stats.samples} samples valid{dataHz ? <> · {dataHz.toFixed(0)} Hz data</> : null}</div>
          <div>{source === "gps" ? "GPS G channels (at the antenna, no CG correction)" : <>{hasGyro ? "Full 3D rotation from the corner gyros" : "No gyro: yaw only, from the GPS path"} · {res.mount.ok ? "orientation detected" : cfg.mount.mode === "manual" ? "orientation: manual" : "orientation: not detected"}</>}</div>
          {!input ? <div>No accelerometer data in this run, so the GPS G channels are used.</div> : null}
          {lapB && !syncB ? <div className="gg-warn">That run is on a different route, so the comparison point follows time into the lap instead of distance.</div> : null}
          {lapB && bSource !== source ? <div className="gg-warn">The comparison lap has no accelerometer data, so it uses GPS G. Compare like with like before reading small differences.</div> : null}
          {res.mount.ok && res.mount.quality.samples > 0 && !res.mount.quality.handednessOk ? <div className="gg-warn">The sensor orientation looks mirrored; check the yaw sign before trusting left and right.</div> : null}
        </div>
        <details className="gg-notes">
          <summary>How this was calculated and what limits it</summary>
          <ul>
            {res.notes.map((n, i) => <li key={i}>{n}</li>)}
            {dataHz && dataHz < 20 ? <li>The data is {dataHz.toFixed(0)} Hz. Angular acceleration is a derivative, so it is coarse at this rate; the lever-arm correction is still applied but is less sharp than at 50 Hz or more. Load the day at a higher rate (the database route takes <code>?hz=50</code>) for better results.</li> : null}
            <li>The only LocusLock inertial data stored is the PIMU accelerometer (ax, ay, az). Its gyro is not logged, so the gyro comes from the four corner modules, assumed to share the gyro axes set below until each is measured.</li>
            <li>Roll and pitch are estimated from speed, yaw rate and the gyro, not measured. Gravity leakage from any error is about 0.017 g per degree.</li>
            <li>The CG and sensor positions are estimates until measured. A 5 cm error in the sensor offset moves the correction by roughly 5 cm × α, up to about 0.015 g in hard transitions.</li>
          </ul>
        </details>
        <details className="gg-setup" key={resetKey}>
          <summary>Vehicle and sensor setup <small>{cfg.cg.provenance === "estimated" || cfg.sensor.provenance === "estimated" ? "contains estimates" : "measured"}</small></summary>
          <Setup cfg={cfg} setCfg={setCfg} detected={res.mount} onReset={() => { setCfgState(DEFAULT_GG_CONFIG); lsSet("gg-config", DEFAULT_GG_CONFIG); setResetKey((k) => k + 1); }} />
        </details>
      </div>
    </div>
  );
}

function Prov({ value, onChange }: { value: Provenance; onChange: (v: Provenance) => void }) {
  return (
    <select className="gg-prov" value={value} onChange={(e) => onChange(e.target.value as Provenance)} aria-label="Estimated or measured" data-estimated={value === "estimated"}>
      <option value="estimated">estimated</option>
      <option value="measured">measured</option>
    </select>
  );
}

function AxisPair({ title, quat, onChange }: { title: string; quat: GGConfig["mount"]["quat"]; onChange: (q: GGConfig["mount"]["quat"]) => void }) {
  const R = matFromQuat(quat);
  const fwd = axisIndex(R[0]), up = axisIndex(R[2]);
  const set = (f: number, u: number) => { const m = mountFromAxes(AXES[u].v, AXES[f].v); if (m) onChange(quatFromMat(m)); };
  return (
    <div className="gg-axes">
      <span>{title}</span>
      <label>forward is sensor <select value={fwd} onChange={(e) => set(Number(e.target.value), up)}>{AXES.map((a, i) => <option key={i} value={i}>{a.label}</option>)}</select></label>
      <label>up is sensor <select value={up} onChange={(e) => set(fwd, Number(e.target.value))}>{AXES.map((a, i) => <option key={i} value={i}>{a.label}</option>)}</select></label>
    </div>
  );
}

function Setup({ cfg, setCfg, detected, onReset }: { cfg: GGConfig; setCfg: (p: Parameters<typeof withConfig>[1]) => void; detected: MountEstimate; onReset: () => void }) {
  const r = leverArm(cfg);
  const vec = (which: "cg" | "sensor", axis: 0 | 1 | 2) => (v: string | number | null) => {
    if (typeof v !== "number") return;
    const cur = which === "cg" ? cfg.cg.position : cfg.sensor.position;
    const next = [...cur] as Vec3; next[axis] = v;
    setCfg(which === "cg" ? { cg: { position: next } } : { sensor: { position: next } });
  };
  const num = (path: (v: number) => Parameters<typeof withConfig>[1]) => (v: string | number | null) => { if (typeof v === "number") setCfg(path(v)); };
  const q = detected.ok ? detected.quality : null;
  return (
    <div className="gg-setup-body">
      <p className="tire-note">Coordinates in metres: X forward, Y left, Z up, origin at the centre of the front axle on the ground. Estimated values are engineering guesses; switch them to measured once someone has measured.</p>
      <div className="gg-grid">
        <fieldset><legend>Geometry <Prov value={cfg.geometry.provenance} onChange={(v) => setCfg({ geometry: { provenance: v } })} /></legend>
          <Field label="Wheelbase" k="gg-wb" value={cfg.geometry.wheelbase} onValue={num((v) => ({ geometry: { wheelbase: v } }))} />
          <Field label="Front track" k="gg-ft" value={cfg.geometry.frontTrack} onValue={num((v) => ({ geometry: { frontTrack: v } }))} />
          <Field label="Rear track" k="gg-rt" value={cfg.geometry.rearTrack} onValue={num((v) => ({ geometry: { rearTrack: v } }))} />
        </fieldset>
        <fieldset><legend>CG position <Prov value={cfg.cg.provenance} onChange={(v) => setCfg({ cg: { provenance: v } })} /></legend>
          <Field label="X" k="gg-cgx" value={cfg.cg.position[0]} onValue={vec("cg", 0)} />
          <Field label="Y" k="gg-cgy" value={cfg.cg.position[1]} onValue={vec("cg", 1)} />
          <Field label="Z (height)" k="gg-cgz" value={cfg.cg.position[2]} onValue={vec("cg", 2)} />
        </fieldset>
        <fieldset><legend>LocusLock position <Prov value={cfg.sensor.provenance} onChange={(v) => setCfg({ sensor: { provenance: v } })} /></legend>
          <Field label="X" k="gg-sx" value={cfg.sensor.position[0]} onValue={vec("sensor", 0)} />
          <Field label="Y" k="gg-sy" value={cfg.sensor.position[1]} onValue={vec("sensor", 1)} />
          <Field label="Z" k="gg-sz" value={cfg.sensor.position[2]} onValue={vec("sensor", 2)} />
        </fieldset>
      </div>
      <p className="gg-arm">Lever arm, CG to sensor: <b>[{r.map((v) => (v >= 0 ? "+" : "") + v.toFixed(3)).join(", ")}] m</b>. A sensor listed &ldquo;slightly forward of the rear-left wheel&rdquo; would have Y near +0.5; the default Y of +0.10 is the value you supplied.</p>

      <div className="gg-grid">
        <fieldset><legend>Sensor orientation <Prov value={cfg.mount.provenance} onChange={(v) => setCfg({ mount: { provenance: v } })} /></legend>
          <span className="seg" role="group" aria-label="Accelerometer orientation">
            <button type="button" aria-pressed={cfg.mount.mode === "auto"} onClick={() => setCfg({ mount: { mode: "auto" } })}>Detect from data</button>
            <button type="button" aria-pressed={cfg.mount.mode === "manual"} onClick={() => setCfg({ mount: { mode: "manual" } })}>Set by hand</button>
          </span>
          {cfg.mount.mode === "manual" ? <AxisPair title="Accelerometer" quat={cfg.mount.quat} onChange={(qq) => setCfg({ mount: { quat: qq } })} /> : null}
          {q ? <p className="gg-detect">Detected from {q.samples} moving samples. Gravity {q.gravityNorm.toFixed(2)} m/s² (should be 9.81). Forward gain {q.forwardGain.toFixed(2)}, lateral gain {q.leftGain.toFixed(2)} (near 1 is good).
            {detected.ok ? <> <button type="button" className="btn" onClick={() => setCfg({ mount: { mode: "manual", quat: quatFromMat(detected.R) } })}>Keep this as manual</button></> : null}</p> : null}
          <AxisPair title="Gyro (corner modules)" quat={cfg.gyroMount.quat} onChange={(qq) => setCfg({ gyroMount: { quat: qq } })} />
          <label className="gg-check"><input type="checkbox" checked={cfg.accelIncludesGravity} onChange={(e) => setCfg({ accelIncludesGravity: e.target.checked })} />Accelerometer includes gravity</label>
        </fieldset>
        <fieldset><legend>Filtering</legend>
          <Field label="Gyro cutoff (Hz, 0 = off)" k="gg-gc" value={cfg.filter.gyroCutoffHz} onValue={num((v) => ({ filter: { gyroCutoffHz: v } }))} />
          <Field label="Accel cutoff (Hz, 0 = off)" k="gg-ac" value={cfg.filter.accelCutoffHz} onValue={num((v) => ({ filter: { accelCutoffHz: v } }))} />
          <Field label="Derivative half window (s)" k="gg-dw" value={cfg.filter.derivativeHalfWindowSec} onValue={num((v) => ({ filter: { derivativeHalfWindowSec: v } }))} />
          <Field label="Gap that ends a segment (ms)" k="gg-gap" value={cfg.filter.maxGapMs} onValue={num((v) => ({ filter: { maxGapMs: v } }))} />
          <Field label="Minimum speed (m/s)" k="gg-ms" value={cfg.validity.minSpeedMps} onValue={num((v) => ({ validity: { minSpeedMps: v } }))} />
          <label className="fld"><span>Roll and pitch</span>
            <select value={cfg.filter.attitude} onChange={(e) => setCfg({ filter: { attitude: e.target.value as GGConfig["filter"]["attitude"] } })}>
              <option value="complementary">estimate (gyro + kinematics)</option><option value="kinematic">estimate (kinematics)</option><option value="level">ignore (level)</option>
            </select>
          </label>
        </fieldset>
        <fieldset><legend>Calibration (sensor axes)</legend>
          {(["X", "Y", "Z"] as const).map((ax, k) => (
            <Field key={ax} label={"Accel bias " + ax + " (m/s²)"} k={"gg-ab" + ax} value={cfg.accelCal.bias[k]} onValue={num((v) => { const bias = [...cfg.accelCal.bias] as Vec3; bias[k] = v; return { accelCal: { bias } }; })} />
          ))}
          {(["X", "Y", "Z"] as const).map((ax, k) => (
            <Field key={"g" + ax} label={"Gyro bias " + ax + " (rad/s)"} k={"gg-gb" + ax} value={cfg.gyroCal.bias[k]} onValue={num((v) => { const bias = [...cfg.gyroCal.bias] as Vec3; bias[k] = v; return { gyroCal: { bias } }; })} />
          ))}
        </fieldset>
      </div>
      <div className="gg-setup-actions"><button type="button" className="btn" onClick={onReset}>Reset to defaults</button><span className="tire-note">Saved in this browser. g = {STANDARD_GRAVITY} m/s².</span></div>
    </div>
  );
}

export type { GGPoint };
