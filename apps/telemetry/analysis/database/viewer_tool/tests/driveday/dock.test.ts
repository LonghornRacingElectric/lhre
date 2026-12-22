import { describe, expect, it } from "vitest";
import { DOCK_PANEL_IDS, restoreOpenPanels, toggleOpenPanel } from "../../src/components/driveday/Dock";

describe("driveday panel dock", () => {
  it("registers Tires and restores its open state", () => {
    expect(DOCK_PANEL_IDS).toContain("tires");
    const open = toggleOpenPanel([], "tires");
    expect(open).toEqual(["tires"]);
    expect(restoreOpenPanels(open, null)).toEqual(["tires"]);
  });

  it("maps the legacy video panel to laps and ignores unknown saved panels", () => {
    expect(restoreOpenPanels(null, "video")).toEqual(["laps"]);
    expect(restoreOpenPanels(["missing"], null)).toEqual([]);
  });
});
