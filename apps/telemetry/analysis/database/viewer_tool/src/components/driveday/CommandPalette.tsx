"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { lsGet } from "@/lib/driveday/storage";
import { PANEL_CHOICES } from "./Dock";
import { usePlayer, useUi } from "./context";

interface Item { id: string; group: string; label: string; hint?: string; run: () => void }

/** Ctrl/Cmd+K: jump to any panel, lap, or window toggle from the keyboard. */
export function CommandPalette({ showPane }: { showPane: (id: "video" | "track" | "analysis") => void }) {
  const p = usePlayer();
  useUi(p);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && !e.shiftKey && !e.altKey) {
        e.preventDefault(); setOpen((v) => !v); setQuery(""); setCursor(0);
      } else if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => { if (open) input.current?.focus(); }, [open]);

  const items = useMemo<Item[]>(() => {
    const out: Item[] = [];
    const close = () => setOpen(false);
    for (const d of PANEL_CHOICES()) {
      out.push({ id: "panel:" + d.id, group: "Panels", label: d.chip, hint: d.title, run: () => {
        const current = lsGet<string[]>("panels", []);
        showPane("analysis");
        window.dispatchEvent(new CustomEvent("driveday:panels", { detail: [...new Set([...current, d.id])] }));
        close();
      } });
    }
    p.session.laps.forEach((l, i) => {
      if (l.kind === "out") return;
      out.push({ id: "lap:" + i, group: "Laps", label: l.name.replace(" (in progress)", ""), hint: (l.dur / 1000).toFixed(3) + " s", run: () => { p.seekLap(i); close(); } });
    });
    for (const [id, label] of [["track", "Show track map"], ["video", "Show video"], ["analysis", "Show analysis drawer"]] as const) {
      out.push({ id: "pane:" + id, group: "Windows", label, run: () => { showPane(id); close(); } });
    }
    return out;
  }, [p, showPane]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = q ? items.filter((i) => (i.label + " " + (i.hint ?? "") + " " + i.group).toLowerCase().includes(q)) : items;
    return list.slice(0, 40);
  }, [items, query]);
  useEffect(() => { setCursor(0); }, [query]);

  if (!open) return null;
  return (
    <div className="cmdk-scrim" onMouseDown={() => setOpen(false)}>
      <div className="cmdk" role="dialog" aria-label="Command palette" onMouseDown={(e) => e.stopPropagation()}>
        <input ref={input} value={query} placeholder="Jump to a panel, lap or window…" aria-label="Search commands"
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); setCursor((c) => Math.min(shown.length - 1, c + 1)); }
            else if (e.key === "ArrowUp") { e.preventDefault(); setCursor((c) => Math.max(0, c - 1)); }
            else if (e.key === "Enter") { e.preventDefault(); shown[cursor]?.run(); }
          }} />
        <ul role="listbox">
          {shown.length ? shown.map((item, i) => (
            <li key={item.id} role="option" aria-selected={i === cursor} className={i === cursor ? "on" : ""}
              onMouseEnter={() => setCursor(i)} onClick={() => item.run()}>
              <span className="g">{item.group}</span><span className="l">{item.label}</span>{item.hint ? <span className="h">{item.hint}</span> : null}
            </li>
          )) : <li className="none">Nothing matches</li>}
        </ul>
      </div>
    </div>
  );
}
