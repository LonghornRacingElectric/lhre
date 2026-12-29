"use client";

import { useEffect, useMemo, useState } from "react";
import { sameRoute } from "@/lib/driveday/comparison";
import { rebuildRun } from "@/lib/driveday/rebuild";
import { runStore } from "@/lib/driveday/storage";
import { driverConsumption, lapSegmentWh, meanPerTraversal, predictionErrors, rms, sessionSegEnergy } from "@/lib/driveday/trackEnergy";
import { useFrame, usePlayer, useUi } from "../context";

const wh = (v: number | null | undefined, d = 1) => (v == null || !Number.isFinite(v) ? "—" : (v >= 0 ? "" : "−") + Math.abs(v).toFixed(d));
const signed = (v: number | null | undefined, d = 1) => (v == null || !Number.isFinite(v) ? "—" : (v >= 0 ? "+" : "−") + Math.abs(v).toFixed(d));

/** Energy used on each stretch of track: this lap, the average per traversal, how well the average predicts a lap, and per driver. */
export function TrackEnergyPanel() {
  const p = usePlayer();
  useUi(p);
  useFrame(p);
  const s = p.session;
  const { segs, RL, runs } = s;
  const { L } = p.curState();
  const own = sessionSegEnergy(s);

  /* Other runs on this route, so drivers can be compared across files. */
  const [others, setOthers] = useState<{ driver: string; perLap: number[][] }[]>([]);
  useEffect(() => {
    let alive = true;
    void (async () => {
      const list = await runStore.list();
      const out: { driver: string; perLap: number[][] }[] = [];
      for (const r of list) {
        if (r.id === s.D.meta.sessId || r.trackId !== s.D.meta.trackId) continue;
        const d = await runStore.get(r.id);
        if (!d || !sameRoute(s.D, d)) continue;
        const rebuilt = rebuildRun(d);
        const perLap = rebuilt.laps.filter((l) => l.kind === "lap").map((l) => lapSegmentWh(l, segs, RL));
        if (perLap.length) out.push({ driver: r.driver || rebuilt.meta.driver || "", perLap });
      }
      if (alive) setOthers(out);
    })();
    return () => { alive = false; };
  }, [s, segs, RL]);

  const perLap = useMemo(() => runs.map((l) => own.perLap.get(l) ?? lapSegmentWh(l, segs, RL)), [runs, own, segs, RL]);
  const errors = useMemo(() => predictionErrors(perLap, segs.length), [perLap, segs.length]);
  const mean = useMemo(() => meanPerTraversal(perLap, segs.length), [perLap, segs.length]);
  const drivers = useMemo(
    () => driverConsumption([{ driver: s.D.meta.driver || "This run", perLap }, ...others], RL),
    [s, perLap, others, RL],
  );

  if (!segs.length || !runs.length) return <div className="empty">Needs at least one timed lap with corners and straights detected.</div>;
  const k = runs.indexOf(L);
  const e = k >= 0 ? errors[k] : null;
  const mine = k >= 0 ? perLap[k] : lapSegmentWh(L, segs, RL);
  const lapRms = rms(errors.map((x) => x.totalError));
  const overall = drivers.length ? drivers.reduce((a, d) => a + d.whPerLap * d.laps, 0) / drivers.reduce((a, d) => a + d.laps, 0) : NaN;
  const me = s.D.meta.driver || "This run";

  return (
    <div className="scroll track-energy">
      <div className="te-cards">
        <div><b>{wh(mine.reduce((a, v) => a + v, 0))} Wh</b><span>Consumed, {L.name.replace(" (in progress)", "")}</span></div>
        <div><b>{wh(mean.reduce((a, v) => a + v, 0))} Wh</b><span>Average per traversal (lap)</span></div>
        <div><b>{e ? signed(e.totalError) + " Wh" : "—"}</b><span>Prediction error{e && Number.isFinite(e.predictedTotal) ? ` (${signed((e.totalError / e.predictedTotal) * 100, 1)}%)` : ""}</span></div>
        <div><b>{wh(lapRms)} Wh</b><span>Typical lap error (RMS)</span></div>
      </div>
      <table>
        <thead>
          <tr><th>Segment</th><th>Consumed (Wh)</th><th>Avg per traversal (Wh)</th><th>Predicted (Wh)</th><th>Error (Wh)</th></tr>
        </thead>
        <tbody>
          {segs.map((g, j) => (
            <tr key={g.name} className={j === p.curSeg ? "on" : ""} tabIndex={0} onClick={() => p.focusSeg(j)}>
              <td><span className={"tg " + g.type}>{g.name}</span></td>
              <td>{wh(mine[j])}</td>
              <td>{wh(mean[j])}</td>
              <td>{e ? wh(e.predicted[j]) : "—"}</td>
              <td><span className={"d " + (!e || !Number.isFinite(e.error[j]) ? "z" : e.error[j] > 0 ? "pos" : "neg")}>{e ? signed(e.error[j]) : "—"}</span></td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="usp" style={{ margin: "6px 10px" }}>Predicted is each segment's average over the other timed laps. Positive error means this lap used more than expected. Energy is bus power over time, so regeneration counts as negative.</p>
      <table>
        <thead>
          <tr><th>Driver</th><th>Laps</th><th>Avg Wh per lap</th><th>Wh per km</th><th>vs all drivers</th></tr>
        </thead>
        <tbody>
          {drivers.map((d) => (
            <tr key={d.driver} className={d.driver === me ? "on" : ""}>
              <td>{d.driver}</td><td>{d.laps}</td><td>{wh(d.whPerLap)}</td><td>{wh(d.whPerKm)}</td>
              <td>{Number.isFinite(overall) && overall ? signed(((d.whPerLap - overall) / overall) * 100, 1) + "%" : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {drivers.length < 2 && <p className="usp" style={{ margin: "6px 10px" }}>Import other runs on this route to compare drivers.</p>}
    </div>
  );
}
