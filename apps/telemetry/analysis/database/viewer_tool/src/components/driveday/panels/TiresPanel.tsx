"use client";

import dynamic from "next/dynamic";
import { useMemo, useState, useSyncExternalStore } from "react";
import { usePlayer, useUi } from "../context";
import {
  CORNERS,
  CORNER_NAMES,
  delta,
  heatHsl,
  innerOuterSpread,
  meanTemp,
  sampleTireData,
  tireClock,
  tireDataForCourse,
  tireRunStart,
  tireInsights,
  tireReadings,
  type Corner,
  type Corners,
  type TireData,
  type TireReading,
  type TireRun,
  type TireViewMode,
} from "@/lib/driveday/tires";

/* Colour of a tread temperature: cool blue, through yellow, to hot red over a typical working range. */
function heat(t: number | null): string {
  if (t == null) return "var(--line)";
  const [h, sat, l] = heatHsl(t);
  return `hsl(${h} ${sat}% ${l}%)`;
}
const f1 = (v: number | null, d = 1) => (v == null ? "—" : v.toFixed(d));
const signed = (v: number | null, d = 1) => (v == null ? "—" : (v > 0 ? "+" : "") + v.toFixed(d));

const CarStage = dynamic(() => import("./Tire3D").then((m) => m.CarStage), {
  ssr: false,
  loading: () => <div className="tire3d-loading">Loading 3D…</div>,
});

const SERIES_COLOR: Corners<string> = { FL: "var(--s1)", FR: "var(--s2)", RL: "var(--rival)", RR: "var(--s3)" };

const PSI_MIN = 8, PSI_MAX = 18;

/** Tiny line across the runs for one tire, with the current run marked. */
function Spark({ vals, cur, color }: { vals: (number | null)[]; cur: number; color: string }) {
  const W = 120, H = 30;
  const ok = vals.filter((v): v is number => v != null);
  if (ok.length < 2) return null;
  let lo = Math.min(...ok), hi = Math.max(...ok);
  if (hi - lo < 0.5) { lo -= 0.5; hi += 0.5; }
  const x = (i: number) => 3 + (i / (vals.length - 1)) * (W - 6);
  const y = (v: number) => 3 + (1 - (v - lo) / (hi - lo)) * (H - 6);
  const pts = vals.map((v, i) => (v == null ? null : [x(i), y(v)] as const)).filter((p): p is readonly [number, number] => !!p);
  const c = vals[cur];
  return (
    <svg className="tire-spark" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden>
      <polyline points={pts.map((p) => p.join(",")).join(" ")} fill="none" stroke={color} strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
      {c != null ? <circle cx={x(cur)} cy={y(c)} r="3" fill={color} /> : null}
    </svg>
  );
}

/** Everything about one tire, laid over the 3D view once the camera has flown to it. */
function TireHud({ corner, data, runIndex, shown, live, dayFrac, onClose }: { corner: Corner; data: TireData; runIndex: number; shown: TireReading; live: boolean; dayFrac: number; onClose: () => void }) {
  const run = data.runs[runIndex], d = data.day;
  const b = run.before[corner], a = run.after[corner];
  const color = SERIES_COLOR[corner];
  const dp = delta(b.psi, shown.psi);
  const wornDay = delta(d.wearStartMm[corner], d.wearEndMm[corner]);
  const worn = wornDay == null ? null : wornDay * dayFrac;
  const maxWear = Math.max(0.5, ...CORNERS.map((c) => d.wearEndMm[c] ?? 0));
  const shoreDay = delta(d.shoreStart[corner], d.shoreEnd[corner]);
  const shore = shoreDay == null ? null : shoreDay * dayFrac;
  const shoreNow = d.shoreStart[corner] == null || shore == null ? null : d.shoreStart[corner]! + shore;
  const wearNow = d.wearStartMm[corner] == null || worn == null ? null : d.wearStartMm[corner]! + worn;
  const notes = tireInsights(data, runIndex, corner);
  const psiFrac = (v: number | null) => (v == null ? 0 : Math.max(0, Math.min(1, (v - PSI_MIN) / (PSI_MAX - PSI_MIN))));
  const zs: { k: "outer" | "mid" | "inner"; label: string }[] = corner.endsWith("L")
    ? [{ k: "outer", label: "Outer" }, { k: "mid", label: "Middle" }, { k: "inner", label: "Inner" }]
    : [{ k: "inner", label: "Inner" }, { k: "mid", label: "Middle" }, { k: "outer", label: "Outer" }];
  return (
    <aside className="tire-hud" onWheel={(e) => e.stopPropagation()} aria-label={`${CORNER_NAMES[corner]} tire details`}>
      <header>
        <b style={{ color }}>{corner}</b>
        <span>{CORNER_NAMES[corner]} · {run.label || "Run " + run.run} · {live ? "live with the timeline" : "static"}</span>
        <button type="button" onClick={onClose} aria-label="Back to whole car">×</button>
      </header>

      <section className="hud-psi">
        <div className="hud-big"><b>{f1(shown.psi)}</b><small>psi</small><em className={dp != null && dp > 0 ? "pos" : ""}>{signed(dp)} since the start of the run</em></div>
        <div className="hud-bar" title={`Gauge ${PSI_MIN} to ${PSI_MAX} psi`}>
          <i className="was" style={{ left: psiFrac(b.psi) * 100 + "%" }} title={`Before ${f1(b.psi)}`} />
          <i className="now" style={{ left: psiFrac(shown.psi) * 100 + "%", background: color }} title={`Now ${f1(shown.psi)}`} />
        </div>
        <div className="hud-sub"><span>Before {f1(b.psi)}</span><span>After {f1(a.psi)}</span></div>
        <Spark vals={data.runs.map((r) => r.after[corner].psi)} cur={runIndex} color={color} />
        <div className="hud-sub"><span>Pressure after each run</span></div>
      </section>

      <section>
        <h5>Tread temperature, °C <small>inner = faces the car</small></h5>
        <div className="hud-zones">
          {zs.map((z) => {
            const vb = b.temp[z.k], va = a.temp[z.k], vs = shown.temp[z.k];
            return (
              <div key={z.k} className="hud-zone" style={{ borderTopColor: heat(vs) }}>
                <small>{z.label}</small>
                <b>{f1(vs, 0)}</b>
                <span>{f1(vb, 0)} → {f1(va, 0)}</span>
                <em>{signed(delta(vb, vs), 0)}</em>
              </div>
            );
          })}
        </div>
        <div className="hud-line"><span>Average</span><b>{f1(meanTemp(shown.temp), 0)} °C</b><span>{f1(meanTemp(b.temp), 0)} → {f1(meanTemp(a.temp), 0)}</span></div>
        <div className="hud-line" title="Inner minus outer. Large and positive: the inside is working harder (camber)."><span>Inner − outer</span><b>{signed(innerOuterSpread(shown.temp), 0)} °C</b><span>{signed(innerOuterSpread(b.temp), 0)} → {signed(innerOuterSpread(a.temp), 0)}</span></div>
        <Spark vals={data.runs.map((r) => meanTemp(r.after[corner].temp))} cur={runIndex} color={color} />
        <div className="hud-sub"><span>Average temperature after each run</span></div>
      </section>

      <section>
        <h5>Whole day</h5>
        <div className="hud-line"><span>Shore A</span><b>{f1(shoreNow)}</b><span>{f1(d.shoreStart[corner])} → {f1(d.shoreEnd[corner])} (now {signed(shore)})</span></div>
        <div className="hud-line"><span>Wear</span><b>{f1(worn, 2)} mm</b><span>{f1(d.wearStartMm[corner], 2)} → {f1(d.wearEndMm[corner], 2)} (now {f1(wearNow, 2)})</span></div>
        <span className="tire-wear"><i style={{ width: Math.min(100, ((worn ?? 0) / maxWear) * 100) + "%", background: color }} /></span>
        {d.compound ? <div className="hud-sub"><span>{d.compound}</span></div> : null}
      </section>

      <ul className="tire-notes">
        {notes.length ? notes.map((n, i) => <li key={i} className={n.level}>{n.text}</li>) : <li className="info">Not enough readings to say anything yet.</li>}
      </ul>
    </aside>
  );
}

const SERIES: Record<Corner, string> = { FL: "var(--s1)", FR: "var(--s2)", RL: "var(--rival)", RR: "var(--s3)" };

/** A line per tire across the runs. */
function Trend({ runs, pick, unit, title }: { runs: TireRun[]; pick: (r: TireRun, c: Corner) => number | null; unit: string; title: string }) {
  const W = 300, H = 110, L = 30, R = 8, T = 8, B = 18;
  const vals = runs.flatMap((r) => CORNERS.map((c) => pick(r, c))).filter((v): v is number => v != null);
  if (!vals.length || runs.length < 1) return null;
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (hi - lo < 1) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.1; lo -= pad; hi += pad;
  const x = (i: number) => L + (runs.length === 1 ? (W - L - R) / 2 : (i / (runs.length - 1)) * (W - L - R));
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  return (
    <figure className="tire-trend">
      <figcaption>{title} <small>{unit}</small></figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title}>
        {[0, 0.5, 1].map((k) => {
          const v = lo + (hi - lo) * k;
          return <g key={k}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="var(--line)" strokeWidth="0.6" /><text x={L - 4} y={y(v) + 3} textAnchor="end" fontSize="8.5" fill="var(--mute)">{v.toFixed(unit === "psi" ? 1 : 0)}</text></g>;
        })}
        <text x={L - 4} y={H - 4} textAnchor="end" fontSize="8.5" fill="var(--mute)">Run</text>
        {runs.map((r, i) => <text key={r.run} x={x(i)} y={H - 4} textAnchor="middle" fontSize="8.5" fill="var(--mute)">R{r.run}</text>)}
        {CORNERS.map((c) => {
          const pts = runs.map((r, i) => [x(i), pick(r, c)] as const).filter((p): p is readonly [number, number] => p[1] != null);
          return (
            <g key={c} stroke={SERIES[c]} fill={SERIES[c]}>
              <polyline points={pts.map((p) => p[0] + "," + y(p[1])).join(" ")} fill="none" strokeWidth="1.6" />
              {pts.map((p, i) => <circle key={i} cx={p[0]} cy={y(p[1])} r="2.2" stroke="none" />)}
            </g>
          );
        })}
      </svg>
    </figure>
  );
}

function DayTable({ data }: { data: TireData }) {
  const d = data.day;
  const maxWear = Math.max(0.5, ...CORNERS.map((c) => d.wearEndMm[c] ?? 0));
  return (
    <div className="tire-day">
      <table>
        <thead>
          <tr><th>Tire</th><th colSpan={3}>Shore A hardness</th><th colSpan={3}>Wear, mm</th></tr>
          <tr className="sub"><th /><th>Start</th><th>End</th><th>Δ</th><th>Start</th><th>End</th><th>Worn</th></tr>
        </thead>
        <tbody>
          {CORNERS.map((c) => {
            const worn = delta(d.wearStartMm[c], d.wearEndMm[c]);
            return (
              <tr key={c}>
                <th style={{ color: SERIES[c] }}>{c}</th>
                <td>{f1(d.shoreStart[c])}</td><td>{f1(d.shoreEnd[c])}</td><td>{signed(delta(d.shoreStart[c], d.shoreEnd[c]))}</td>
                <td>{f1(d.wearStartMm[c], 2)}</td><td>{f1(d.wearEndMm[c], 2)}</td>
                <td>
                  <span className="tire-wear"><i style={{ width: Math.min(100, ((worn ?? 0) / maxWear) * 100) + "%", background: SERIES[c] }} /></span>
                  <b>{f1(worn, 2)}</b>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="tire-note">Softer rubber grips more; Shore A rising through the day means the tires are hardening. Wear is measured depth lost.</p>
    </div>
  );
}

/** Follow the playhead: which run it is in and how far through (quantised, so React only re-renders on a visible change). */
function useTireClock(p: ReturnType<typeof usePlayer>, data: TireData, on: boolean): { index: number; progress: number } {
  const key = () => {
    const c = tireClock(data, p.T + p.T0, p.T0, p.T0 + p.TD);
    return c.index * 1000 + Math.round(c.progress * 200);
  };
  const k = useSyncExternalStore(on ? p.frame.subscribe : () => () => {}, key, key);
  return { index: Math.floor(k / 1000), progress: (k % 1000) / 200 };
}

/** Tire viewer: pressure and tread temperature for each tire, hardness and wear for the day.
    It follows the timeline: the run changes as the playhead moves, and readings build through each run.
    Picking a run in the menu moves the playhead to the start of that run. */
export function TiresPanel() {
  const p = usePlayer();
  useUi(p);
  const real = p.session.D.tires;
  const data = useMemo(() => real ?? sampleTireData(), [real]);
  const [pick, setPick] = useState<Corner | null>(null);
  const [viewMode, setViewMode] = useState<TireViewMode>("timeline");
  const courseData = useMemo(() => tireDataForCourse(data, p.T0, p.T0 + p.TD), [data, p.T0, p.TD]);
  const runs = courseData.runs;
  const clock = useTireClock(p, courseData, true);
  const runIndex = Math.min(clock.index, runs.length - 1);
  const run = runs[runIndex];
  const progress = clock.progress;
  const shownAll = useMemo(() => (run ? tireReadings(run, progress, viewMode) : null), [run, progress, viewMode]);
  // whole-day progress uses each run's place in the full session, so it stays continuous when the runs are split into courses
  const dayIndex = run ? Math.max(0, data.runs.findIndex((r) => r.run === run.run)) : 0;
  const dayFrac = Math.min(1, (dayIndex + progress) / Math.max(1, data.runs.length));
  const seekRun = (i: number) => {
    const r = runs[i];
    if (!r) return;
    const start = tireRunStart(courseData, i, p.T0, p.T0 + p.TD);
    if (start != null) p.setT(start - p.T0);
  };
  return (
    <div className="tires">
      {run && shownAll ? (
        <>
          <div className="tire-bar">
            {data.source === "sample"
              ? <span className="tire-badge" title="No tire readings were attached to this session. Trackside Live will supply real ones; the layout is the same.">Sample data</span>
              : <span className="mono">Trackside Live{data.day.compound ? " · " + data.day.compound : ""}</span>}
            <label className="tire-runsel">
              <span>Run</span>
              <select value={runIndex} onChange={(e) => seekRun(Number(e.target.value))} aria-label="Run: moves the timeline to the start of that run">
                {runs.map((r, i) => <option key={r.run} value={i}>{r.label || "Run " + r.run}</option>)}
              </select>
            </label>
            <label className="tire-runsel">
              <span>Readings</span>
              <select value={viewMode} onChange={(e) => setViewMode(e.target.value as TireViewMode)} aria-label="Tire reading view">
                <option value="timeline">Timeline</option>
                <option value="before">Before</option>
                <option value="after">After</option>
              </select>
            </label>
            <span className="tire-prog" title={"Playhead is " + Math.round(progress * 100) + "% through this run"}><i style={{ width: Math.round(progress * 100) + "%" }} /></span>
            <span className="tire-legend-inline" title="Tread temperature, cool to hot. Inner is the edge facing the car.">
              <i style={{ background: heat(30) }}>30</i><i style={{ background: heat(60) }}>60</i><i style={{ background: heat(90) }}>90 °C</i>
            </span>
          </div>
          <div className="tire-carview">
            <CarStage reading={shownAll} selected={pick} onSelect={setPick} sample={data.source === "sample"}>
              {pick ? <TireHud key={pick} corner={pick} data={courseData} runIndex={runIndex} shown={shownAll[pick]} live={viewMode === "timeline"} dayFrac={dayFrac} onClose={() => setPick(null)} /> : null}
            </CarStage>
            <div className="tire-pickbar" role="group" aria-label="Select a tire">
              {CORNERS.map((c) => {
                const r = shownAll[c];
                return (
                  <button key={c} type="button" className={"tire-pick " + c.toLowerCase()} aria-pressed={pick === c} onClick={() => setPick(pick === c ? null : c)}>
                    <b>{c}</b><span>{f1(r.psi)} psi</span><span>{f1(meanTemp(r.temp), 0)} °C</span>
                  </button>
                );
              })}
            </div>
          </div>
          <p className="tire-note tire-rule">Click a tire for every number. Play or scrub the timeline and the tires follow. The hints are rules of thumb, not a diagnosis.</p>
          <div className="tire-trends">
            <Trend runs={runs} unit="psi" title="Pressure after each run" pick={(r, c) => r.after[c].psi} />
            <Trend runs={runs} unit="°C" title="Average tread temperature after each run" pick={(r, c) => meanTemp(r.after[c].temp)} />
            <div className="tire-key">{CORNERS.map((c) => <span key={c}><i style={{ background: SERIES[c] }} />{c}</span>)}</div>
          </div>
        </>
      ) : <p className="empty">No run readings yet.</p>}

      <h4 className="tire-h">Drive day, all tires</h4>
      <DayTable data={data} />
    </div>
  );
}
