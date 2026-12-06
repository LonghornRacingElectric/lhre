"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { lsGet, lsSet } from "@/lib/driveday/storage";
import { AnalysisWindow } from "./AnalysisWindow";
import { Menu } from "./Menu";
import { usePlayer, useUi } from "./context";
import { CarPanel } from "./panels/CarPanel";
import { CellsPanel } from "./panels/CellsPanel";
import { ChartPanel, CHARTS } from "./panels/ChartPanels";
import { ComparePanel } from "./panels/ComparePanel";
import { CornersPanel } from "./panels/CornersPanel";
import { EnergyPanel } from "./panels/EnergyPanel";
import { GGPanel } from "./panels/GGPanel";
import { DriverPanel } from "./panels/DriverPanel";
import { LapsPanel } from "./panels/LapsPanel";
import { AlertsPanel, DebriefPanel, NotesPanel, SetupPanel } from "./panels/TextPanels";
import { TiresPanel } from "./panels/TiresPanel";
import { TracePanel } from "./panels/TracePanel";
import { DrivingReviewPanel, QualityPanel, ReportPanel, SetupComparePanel } from "./panels/ReviewPanels";
import { Button } from "@/components/ui/button";
import { ArrowLeftRight } from "lucide-react";

interface PanelDef {
  id: string;
  chip: string;
  title: string;
  body: ReactNode;
}

const MAIN = ["driver", "laps", "trace", "corners"];

const LEAVES: PanelDef[] = [
  { id: "driver", chip: "Driver", title: "Driver view", body: <DriverPanel /> },
  { id: "laps", chip: "Laps", title: "Laps and cones", body: <LapsPanel /> },
  { id: "trace", chip: "Telemetry", title: "Telemetry by distance", body: <TracePanel /> },
  { id: "corners", chip: "Corners", title: "Corners, straights and braking", body: <CornersPanel /> },
  { id: "compare", chip: "Compare", title: "Lap comparison", body: <ComparePanel /> },
  { id: "quality", chip: "Data quality", title: "Data quality", body: <QualityPanel /> },
  { id: "driving", chip: "Driving review", title: "Braking and section comparison", body: <DrivingReviewPanel /> },
  { id: "setupcompare", chip: "Setup comparison", title: "Setup comparison", body: <SetupComparePanel /> },
  { id: "report", chip: "Export debrief", title: "Shareable debrief", body: <ReportPanel /> },
  { id: "debrief", chip: "Debrief", title: "Debrief", body: <DebriefPanel /> },
  { id: "notes", chip: "Bookmarks", title: "Notes and video bookmarks", body: <NotesPanel /> },
  { id: "setup", chip: "Setup", title: "Run setup and notes", body: <SetupPanel /> },
  { id: "car", chip: "Car", title: "Car state", body: <CarPanel /> },
  { id: "cells", chip: "Cells", title: "Battery cells", body: <CellsPanel /> },
  { id: "gg", chip: "GG", title: "GG diagram: acceleration at the CG", body: <GGPanel /> },
  { id: "tires", chip: "Tires", title: "Tires: pressure, temperature, hardness and wear", body: <TiresPanel /> },
  { id: "energy", chip: "Energy plan", title: "Energy plan", body: <EnergyPanel /> },
  ...CHARTS.map((c) => ({
    id: c.id,
    chip: { sect: "Sectors", pedal: "Pedals", wh: "Energy/lap", kw: "Power", soc: "SOC", pv: "Pack V", cv: "Cell V", celltime: "Cell temps", temp: "Temps" }[c.id] ?? c.title,
    title: c.title,
    body: <ChartPanel id={c.id} />,
  })),
  { id: "alerts", chip: "Alerts", title: "Limit alerts", body: <AlertsPanel /> },
];

<<<<<<< HEAD
/** Related views shown together in one window, stacked so everything is visible at once. Each section can be collapsed. */
interface MergeDef { id: string; chip: string; title: string; members: { id: string; label: string; open?: boolean }[] }
const MERGES: MergeDef[] = [
  { id: "battery", chip: "Battery", title: "Battery: state of charge, voltage and cells", members: [{ id: "soc", label: "State of charge" }, { id: "pv", label: "Pack voltage" }, { id: "cv", label: "Cell voltage" }, { id: "cells", label: "Cells" }] },
  { id: "energy", chip: "Energy", title: "Energy: power, energy per lap and plan", members: [{ id: "kw", label: "Power" }, { id: "wh", label: "Energy per lap" }, { id: "energy", label: "Energy plan" }] },
  { id: "temps", chip: "Temps", title: "Temperatures", members: [{ id: "temp", label: "Temperatures" }, { id: "celltime", label: "Cell temperatures" }] },
  { id: "compare", chip: "Comparison", title: "Comparison: laps, driving and setup", members: [{ id: "compare", label: "Lap comparison" }, { id: "driving", label: "Braking and section comparison" }, { id: "setupcompare", label: "Setup comparison" }, { id: "quality", label: "Data quality", open: false }] },
  { id: "notes", chip: "Notes", title: "Notes, debrief and setup", members: [{ id: "alerts", label: "Limit alerts" }, { id: "debrief", label: "Debrief" }, { id: "notes", label: "Bookmarks" }, { id: "setup", label: "Run setup" }, { id: "report", label: "Export debrief", open: false }] },
];
const leafOf = (id: string) => LEAVES.find((d) => d.id === id)!;
const MERGED_TO = new Map<string, string>(MERGES.flatMap((m) => m.members.map((x) => [x.id, m.id] as const)));
const MERGED_IDS = new Set(MERGES.map((m) => m.id));
/** An id from an older saved layout (or other code) maps to the window that now holds it. */
const topId = (id: string) => MERGED_TO.get(id) ?? id;

const PANELS: PanelDef[] = [
  ...LEAVES.filter((d) => !MERGED_TO.has(d.id)),
  ...MERGES.map((m) => ({
    id: m.id, chip: m.chip, title: m.title,
    body: <div className="stack">{m.members.map((x) => (
      <details key={x.id} className="stack-sec" open={x.open !== false}>
        <summary>{x.label}</summary>
        <div className="stack-body">{leafOf(x.id).body}</div>
      </details>
    ))}</div>,
  })),
];
/** What the search box matches on: the panel name plus the names of everything merged into it. */
const KEYWORDS = new Map<string, string>(MERGES.map((m) => [m.id, m.members.map((x) => x.label + " " + leafOf(x.id).chip).join(" ")]));
=======
export const DOCK_PANEL_IDS = PANELS.map((panel) => panel.id);

export function restoreOpenPanels(stored: string[] | null, saved: string | null): string[] {
  const initial = stored ?? (saved ? [saved === "video" ? "laps" : saved] : []);
  const valid = [...new Set(initial)].filter((id) => DOCK_PANEL_IDS.includes(id));
  return valid.length || !initial.includes("replay3d") ? valid : ["driver"];
}

export function toggleOpenPanel(current: string[], id: string): string[] {
  if (!DOCK_PANEL_IDS.includes(id)) return current;
  return current.includes(id) ? current.filter((value) => value !== id) : [...current, id];
}
>>>>>>> 32ffd1b6bc4b2607e42b885180475603cd8d7362

/** Independent analysis panels share one playback clock. */
export function Dock() {
  const [axis, setAxis] = useState<"vertical" | "horizontal">(() => lsGet("analysis-axis", "vertical"));
  const changeAxis = (next: "vertical" | "horizontal") => { setAxis(next); lsSet("analysis-axis", next); };
  const p = usePlayer();
  useUi(p);
  const [open, setOpen] = useState<string[]>(() => {
    const saved = lsGet<string | null>("panel", "driver");
<<<<<<< HEAD
    const stored = lsGet<string[]>("panels", saved ? [saved === "video" ? "laps" : saved] : []);
    const valid = [...new Set(stored.map(topId))].filter(id => PANELS.some(panel => panel.id === id));
    return valid.length || !stored.includes("replay3d") ? valid : ["driver"];
=======
    const stored = lsGet<string[] | null>("panels", null);
    return restoreOpenPanels(stored, saved);
>>>>>>> 32ffd1b6bc4b2607e42b885180475603cd8d7362
  });
  useEffect(() => {
    const select = (event: Event) => {
      const detail = (event as CustomEvent<string[] | string | null>).detail;
      const next = [...new Set((Array.isArray(detail) ? detail : detail ? [detail] : []).map(topId))].filter(id => PANELS.some(panel => panel.id === id));
      setOpen(next); lsSet("panels", next); p.schedule(true);
    };
    window.addEventListener("driveday:panel", select); window.addEventListener("driveday:panels", select);
    return () => { window.removeEventListener("driveday:panel", select); window.removeEventListener("driveday:panels", select); };
  }, [p]);
  /* How many panels fit: side by side each needs about 300px; stacked, a narrow dock gets fewer. */
  const dockRef = useRef<HTMLElement>(null);
  const [width, setWidth] = useState(1000);
  useEffect(() => {
    const el = dockRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth || 1000));
    ro.observe(el); setWidth(el.clientWidth || 1000);
    return () => ro.disconnect();
  }, []);
  const maxOpen = axis === "horizontal" ? Math.max(1, Math.floor(width / 300)) : width < 480 ? 3 : 6;
  useEffect(() => {
    setOpen(current => {
      if (current.length <= maxOpen) return current;
      const next = current.slice(current.length - maxOpen); lsSet("panels", next); return next;
    });
  }, [maxOpen]);
  const toggle = (id: string) => {
    setOpen(current => {
<<<<<<< HEAD
      let next = current.includes(id) ? current.filter(value => value !== id) : [...current, id];
      if (next.length > maxOpen) next = next.slice(next.length - maxOpen); // the oldest panel makes room
=======
      const next = toggleOpenPanel(current, id);
>>>>>>> 32ffd1b6bc4b2607e42b885180475603cd8d7362
      lsSet("panels", next); lsSet("panel", next[0] ?? null); return next;
    }); p.schedule(true);
  };
  const label = (d: PanelDef) => {
    if (d.id === "notes") { const n = p.analysis.alerts.length + p.user.marks.length; return n ? `${d.chip} (${n})` : d.chip; }
    return d.chip;
  };
  const chip = (d: PanelDef) => (
    <Button variant="tab" size="ctl" key={d.id} type="button" aria-pressed={open.includes(d.id)} onClick={() => toggle(d.id)}>{label(d)}</Button>
  );
  const selected = open.map(id => PANELS.find(d => d.id === id)!).filter(Boolean);

  /* search every panel, including the ones inside groups */
  const [query, setQuery] = useState("");
  const matches = (() => {
    const q = query.trim().toLowerCase();
    if (!q) return [];
    return PANELS.filter((d) => (d.chip + " " + d.title + " " + d.id + " " + (KEYWORDS.get(d.id) ?? "")).toLowerCase().includes(q)).slice(0, 8);
  })();
  const openMatch = (id: string) => {
    const target = id;
    setQuery("");
    setOpen(current => {
      if (current.includes(target)) return current;
      let next = [...current, target];
      if (next.length > maxOpen) next = next.slice(next.length - maxOpen);
      lsSet("panels", next); lsSet("panel", next[0] ?? null); return next;
    }); p.schedule(true);
  };
  return (
    <aside className="dock" aria-label="Panels" ref={dockRef}>
      <div className="chips" id="chips">
        {[...new Set([...MAIN, ...open.filter(id => PANELS.some(panel => panel.id === id))])].map((id) => chip(PANELS.find((d) => d.id === id)!))}
<<<<<<< HEAD
        <button className="chip" type="button" aria-label="Arrange analysis panels side by side" aria-pressed={axis === "horizontal"} onClick={() => changeAxis(axis === "horizontal" ? "vertical" : "horizontal")}>⇄</button>
        <span className="panel-search">
          <input type="search" value={query} placeholder="Find panel…" aria-label="Search panels" onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && matches[0]) openMatch(matches[0].id); if (e.key === "Escape") setQuery(""); }} />
          {matches.length ? <ul role="listbox" aria-label="Matching panels">
            {matches.map((d) => <li key={d.id}><button type="button" role="option" aria-selected="false" onClick={() => openMatch(d.id)}>{d.chip}</button></li>)}
          </ul> : query.trim() ? <ul><li className="none">No panel matches</li></ul> : null}
        </span>
=======
        <Button variant="tab" size="ctl" type="button" aria-label="Arrange analysis panels side by side" aria-pressed={axis === "horizontal"} onClick={() => changeAxis(axis === "horizontal" ? "vertical" : "horizontal")}><ArrowLeftRight aria-hidden="true" /></Button>
>>>>>>> 32ffd1b6bc4b2607e42b885180475603cd8d7362
        <Menu label={p.analysis.alerts.length ? "More •" : "More"} chip wide>
          {PANELS.filter((d) => !MAIN.includes(d.id) && !open.includes(d.id)).map(chip)}
        </Menu>
      </div>
      <div className={"panels" + (selected.length > 1 ? " multi-panels" : "")} id="panels" data-axis={axis}>
        {selected.length ? selected.map(cur => (
          <AnalysisWindow key={cur.id} id={cur.id} title={cur.title} layoutKey={axis + open.join(",")} onClose={() => toggle(cur.id)} onMove={(source, side) => { if (side) changeAxis("horizontal"); setOpen(current => {
            const next = [...current]; const from = next.indexOf(source), to = next.indexOf(cur.id);
            if (from < 0 || to < 0) return current;
            next.splice(from, 1); const target = next.indexOf(cur.id); next.splice(target + (side === "right" ? 1 : 0), 0, source); lsSet("panels", next); return next;
          }); }}>{cur.body}</AnalysisWindow>
        )) : (
          <div className="empty">No panels open. Pick one above.</div>
        )}
      </div>
    </aside>
  );
}
