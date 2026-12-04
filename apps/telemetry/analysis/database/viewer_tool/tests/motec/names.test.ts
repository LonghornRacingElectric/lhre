import { describe, expect, it } from "vitest";

import { safeExportName, safeLiveName, trimUnderscores } from "@/lib/motec/names";

describe("trimUnderscores", () => {
  it("trims leading and trailing underscores and keeps inner ones", () => {
    expect(trimUnderscores("__a__b__")).toBe("a__b");
    expect(trimUnderscores("ab")).toBe("ab");
  });

  it("returns an empty string for only underscores", () => {
    expect(trimUnderscores("")).toBe("");
    expect(trimUnderscores("____")).toBe("");
  });
});

describe("safeExportName", () => {
  it("keeps the old names", () => {
    expect(safeExportName("Orion__2026_11_30")).toBe("Orion__2026_11_30");
    expect(safeExportName(" Orion  car/../x ")).toBe("Orion_car_.._x");
    expect(safeExportName("Orion v2.1-a")).toBe("Orion_v2.1-a");
  });

  it("falls back to export when nothing is left", () => {
    expect(safeExportName("")).toBe("export");
    expect(safeExportName("///")).toBe("export");
  });

  it("stays fast on a long run of underscores", () => {
    // A safe character must follow the run. The old /^_+|_+$/ trim was
    // quadratic on an inner run and ran past the test timeout.
    const input = "a" + "_".repeat(200_000) + "b";
    expect(safeExportName(input)).toBe(input);
  });
});

describe("safeLiveName", () => {
  it("keeps the old names", () => {
    expect(safeLiveName("live_orion_track_latest")).toBe("live_orion_track_latest");
    expect(safeLiveName("Orion__live latest")).toBe("Orion__live_latest");
    expect(safeLiveName("a//b")).toBe("a__b");
  });

  it("falls back to live when nothing is left", () => {
    expect(safeLiveName("")).toBe("live");
    expect(safeLiveName("  ")).toBe("live");
  });

  it("stays fast on a long run of underscores", () => {
    const input = "a" + "_".repeat(200_000) + "b";
    expect(safeLiveName(input)).toBe(input);
  });
});
