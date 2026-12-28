// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { PlayerCtx } from "../../src/components/driveday/context";
import { GGPanel } from "../../src/components/driveday/panels/GGPanel";
import type { Player } from "../../src/lib/driveday/player";
import { prepareLap } from "../../src/lib/driveday/session";
import { runStore } from "../../src/lib/driveday/storage";
import { CH_KEYS, type ChKey, type RawLap } from "../../src/lib/driveday/types";
import { recordingCanvas } from "./fixtures/canvas";

function constantSpeedLap(name: string, speedMps: number, t0: number) {
  const t = Array.from({ length: 101 }, (_, i) => i * 100);
  const u = t.map((ms) => (ms / 1000) * speedMps);
  const zeros = t.map(() => 0);
  const dur = t[t.length - 1];
  const dist = u[u.length - 1];
  const channels = Object.fromEntries(CH_KEYS.map((key) => [key, zeros])) as Record<ChKey, number[]>;
  const raw: RawLap = {
    name, kind: "lap", t0, t1: t0 + dur, dur, sec: [],
    pts: u.map((x) => [x, 0, speedMps, x, 0]),
    dist, vmax: speedMps, vavg: speedMps, dev: 0, wh: null, whOut: null, whIn: null,
    ch: { ...channels, t, u, cells: [] },
    imu: { t, ch: { imu_ax: zeros, imu_ay: zeros, imu_az: t.map(() => 9.80665) } },
  };
  return prepareLap(raw, 1, 1);
}

afterEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it.each([
  { source: "Accel", spd: "mph", unit: "mph", live: 34, primary: 34.0, comparison: 44.7, top: 45 },
  { source: "Accel", spd: "kph", unit: "km/h", live: 55, primary: 54.7, comparison: 72.0, top: 80 },
  { source: "GPS G", spd: "mph", unit: "mph", live: 34, primary: 34.0, comparison: 44.7, top: 45 },
  { source: "GPS G", spd: "kph", unit: "km/h", live: 55, primary: 54.7, comparison: 72.0, top: 80 },
] as const)("displays $source speeds in $unit for both laps", async ({ source, spd, unit, live, primary, comparison, top }) => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  vi.spyOn(runStore, "list").mockResolvedValue([]);

  const drawings = new WeakMap<HTMLCanvasElement, ReturnType<typeof recordingCanvas>>();
  vi.spyOn(HTMLCanvasElement.prototype, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 700, 240));
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(function (this: HTMLCanvasElement) {
    const drawing = drawings.get(this) ?? recordingCanvas(700, 240);
    drawings.set(this, drawing);
    return drawing.ctx;
  });

  const lap = constantSpeedLap("Lap 1", 15.2, 0);
  const fasterLap = constantSpeedLap("Lap 2", 20, 11_000);
  const painters = new Map<string, () => void>();
  const player = {
    units: { spd, temp: "C" },
    laps: [lap, fasterLap],
    session: { D: { meta: { sessId: "test" } } },
    RL: fasterLap.dist,
    curState: () => ({ L: lap, rel: 5_000 }),
    ui: { subscribe: () => () => {}, getVersion: () => 0 },
    schedule: () => {},
    addPainter: (id: string, paint: () => void) => {
      painters.set(id, paint);
      return () => painters.delete(id);
    },
  } as unknown as Player;

  const container = document.body.appendChild(document.createElement("div"));
  const root = createRoot(container);
  try {
    await act(async () => {
      root.render(createElement(PlayerCtx.Provider, { value: player }, createElement(GGPanel)));
    });
    const sourceButton = [...container.querySelectorAll("button")].find((button) => button.textContent === source)!;
    act(() => sourceButton.click());
    expect(sourceButton.getAttribute("aria-pressed")).toBe("true");

    const select = (label: string, value: string) => {
      const element = container.querySelector<HTMLSelectElement>(`select[aria-label="${label}"]`)!;
      element.value = value;
      act(() => element.dispatchEvent(new Event("change", { bubbles: true })));
    };
    select("Laps shown", "0");
    select("Compare against", "this");
    select("Comparison lap", "1");

    for (const label of ["Average speed", "Max speed"]) {
      const row = [...container.querySelectorAll("tbody tr")].find((tr) => tr.querySelector("th")?.textContent === label)!;
      expect.soft([...row.querySelectorAll("td")].map((cell) => cell.textContent), label)
        .toEqual([`${primary.toFixed(1)} ${unit}`, `${comparison.toFixed(1)} ${unit}`]);
    }

    painters.get("gg")!();
    const diagram = drawings.get(container.querySelector<HTMLCanvasElement>(".gg-canvas")!)!.rec;
    expect.soft(diagram.text.find((label) => label.startsWith("Gx "))).toMatch(new RegExp(` ${live} ${unit}$`));

    painters.get("gg-speed")!();
    const plot = drawings.get(container.querySelector<HTMLCanvasElement>(".gg-speed")!)!.rec;
    expect.soft(plot.text).toContain(`Speed (${unit})`);
    const ticks = plot.calls.filter(({ name, args }) => name === "fillText" && /^\d+$/.test(String(args[0])));
    const [topLabel, , topY] = ticks[ticks.length - 1].args as [string, number, number];
    const bottomY = Number(ticks[0].args[2]);
    expect.soft(Number(topLabel)).toBe(top);

    // Read the speeds from the two trace markers against the displayed axis.
    const markerSpeeds = plot.calls.filter(({ name, args }) => name === "arc" && args[2] === 3.2)
      .map(({ args }) => ((bottomY - Number(args[1])) / (bottomY - topY)) * Number(topLabel));
    expect(markerSpeeds).toHaveLength(2);
    expect.soft(markerSpeeds[0]).toBeCloseTo(primary, 1);
    expect.soft(markerSpeeds[1]).toBeCloseTo(comparison, 1);
  } finally {
    act(() => root.unmount());
    container.remove();
  }
});
