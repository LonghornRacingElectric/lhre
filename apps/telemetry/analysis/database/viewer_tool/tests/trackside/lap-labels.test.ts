import { describe, expect, it } from "vitest";
import { renumberLaps } from "../../src/lib/trackside/lapLabels";

const L = (label: string) => ({ label });

describe("renumberLaps", () => {
  it("closes the gap after a deleted lap", () => {
    expect(renumberLaps([L("Lap 1"), L("Lap 3"), L("Lap 4")]).map((l) => l.label)).toEqual(["Lap 1", "Lap 2", "Lap 3"]);
  });
  it("keeps the Lap/Manual prefix and leaves custom labels alone", () => {
    expect(renumberLaps([L("Lap 1"), L("Manual 3"), L("Cone run"), L("Lap 9")]).map((l) => l.label))
      .toEqual(["Lap 1", "Manual 2", "Cone run", "Lap 4"]);
  });
  it("is a no-op when already sequential", () => {
    const a = [L("Lap 1"), L("Lap 2")];
    expect(renumberLaps(a)).toEqual(a);
  });
});
