'use client';
import { useState } from "react";
import { Plus } from "lucide-react";
import { parseLapTimeInput } from "@/lib/trackside/lapTime";

export function submitManualLapDraft(text: string, onAdd: (durationMs: number) => boolean | void, clear: () => void): boolean {
  const ms = parseLapTimeInput(text);
  if (ms == null || ms <= 0 || onAdd(ms) === false) return false;
  clear();
  return true;
}

// Type a lap time the car's timing did not capture (official timing, a
// stopwatch, a lap logged before the page was open). Same parser as the
// click-to-edit lap-time cell, so "1:23.45" and "83.45" both work.
interface Props {
  disabled?: boolean;
  value?: string;
  onValueChange?: (value: string) => void;
  onAdd: (durationMs: number) => boolean | void;
}

export function ManualLapEntry({ disabled, value, onValueChange, onAdd }: Props) {
  const [localText, setLocalText] = useState("");
  const text = value ?? localText;
  const setText = onValueChange ?? setLocalText;
  const ms = parseLapTimeInput(text);
  const ok = ms != null && ms > 0;
  return (
    <form
      style={{ display: "flex", gap: 6, alignItems: "center", marginTop: 8 }}
      onSubmit={(e) => { e.preventDefault(); if (ok) submitManualLapDraft(text, onAdd, () => setText("")); }}
    >
      <input
        value={text}
        disabled={disabled}
        placeholder="m:ss.ss"
        aria-label="Manual lap time"
        inputMode="decimal"
        style={{ width: 96 }}
        onChange={(e) => setText(e.target.value)}
      />
      <button type="submit" className="tool" disabled={disabled || !ok} title="Add a lap by its time (official timing or a stopwatch). No samples or energy; counts toward laps and the average.">
        <Plus size={14} /> Add time
      </button>
    </form>
  );
}
