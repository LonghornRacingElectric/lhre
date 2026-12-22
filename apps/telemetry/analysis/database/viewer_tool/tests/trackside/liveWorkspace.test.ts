import { describe, expect, it } from "vitest";
import { workspacePresentation } from "../../src/components/trackside/LiveWorkspace";
import { submitManualLapDraft } from "../../src/components/trackside/ManualLapEntry";
import {
  ROLE_PRESETS,
  applyPreset,
  captureSnapshot,
  clampFloatingPanels,
  defaultLayout,
  restoreSnapshot,
  showPanel,
  type PanelDef,
} from "../../src/lib/trackside/liveWorkspace";

const defs: PanelDef[] = [
  { id: "laps", title: "Laps" },
  { id: "status", title: "Car status", defaultVisible: false },
];

describe("Trackside Live workspace", () => {
  it("uses the stacked fallback until desktop is confirmed", () => {
    expect(workspacePresentation(null, "desktop", "fallback")).toBe("fallback");
    expect(workspacePresentation(false, "desktop", "fallback")).toBe("fallback");
    expect(workspacePresentation(true, "desktop", "fallback")).toBe("desktop");
  });

  it("shows a focus target without changing other saved panel settings", () => {
    const layout = defaultLayout(defs);
    layout.panels.status.floating = true;
    layout.panels.status.x = 720;
    const focused = showPanel(layout, "status");
    expect(focused.panels.status.visible).toBe(true);
    expect(focused.panels.status.floating).toBe(true);
    expect(focused.panels.status.x).toBe(720);
  });

  it("captures and restores column and floating geometry separately from role presets", () => {
    const layout = defaultLayout(defs);
    layout.cols = 2;
    layout.colWeights = [0.7, 1.8];
    layout.colManual = [true, false];
    layout.panels.laps.floating = true;
    layout.panels.laps.x = 640;
    layout.panels.laps.y = 250;
    layout.panels.laps.width = 520;
    layout.panels.laps.height = 500;

    const restored = restoreSnapshot(captureSnapshot(layout), defs);
    expect(restored).toEqual(layout);
    const role = applyPreset(layout, ROLE_PRESETS.Focus, defs);
    expect(role.colWeights).toEqual([1, 1]);
    expect(role.colManual).toEqual([false, false]);
    expect(role.panels.laps.floating).toBe(false);
  });

  it("clamps floating windows on mount and leaves in-bounds layouts untouched", () => {
    const layout = defaultLayout(defs);
    layout.panels.laps.floating = true;
    layout.panels.laps.x = 1000;
    layout.panels.laps.y = 900;
    layout.panels.laps.width = 500;
    const clamped = clampFloatingPanels(layout, 800, 600);
    expect(clamped.panels.laps).toMatchObject({ x: 292, y: 520, width: 500 });
    expect(clampFloatingPanels(clamped, 800, 600)).toBe(clamped);
  });
});

describe("manual lap draft submission", () => {
  it("clears only after a valid lap is accepted", () => {
    const cleared: string[] = [];
    const clear = () => cleared.push("clear");
    expect(submitManualLapDraft("1:23.45", () => false, clear)).toBe(false);
    expect(submitManualLapDraft("not a lap", () => true, clear)).toBe(false);
    expect(cleared).toEqual([]);
    expect(submitManualLapDraft("1:23.45", (ms) => ms === 83450, clear)).toBe(true);
    expect(cleared).toEqual(["clear"]);
  });
});
