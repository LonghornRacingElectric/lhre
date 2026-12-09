import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { EmptyViewer, Header } from "../../src/components/driveday/Header";
import { PlayerCtx } from "../../src/components/driveday/context";
import type { Player } from "../../src/lib/driveday/player";

describe("driveday header", () => {
  const renderHeader = () => {
    const analysis = {
      valid: () => false,
      adj: () => 0,
      conesOf: () => 0,
      pen: () => 0,
      bestLap: 0,
      theo: 0,
      bestSec: [],
    };
    const player = {
      ui: { subscribe: () => () => {}, getVersion: () => 0 },
      analysis,
      units: { spd: "mph", temp: "C" },
      setUnits: () => {},
      session: {
        D: { meta: { name: "Test", driver: "Driver", venue: "Venue", event: "Event" }, quality: { sampleTimes: [] } },
        runs: [],
        TLAPS: [],
        RL: 100,
        open: false,
      },
    } as unknown as Player;
    return renderToStaticMarkup(createElement(
      PlayerCtx.Provider,
      { value: player },
      createElement(Header, {
        runs: [], current: null, theme: "auto", onTheme: () => {}, onSelect: () => {}, onRemove: () => {},
        onDb: () => {}, onImport: () => {}, onCache: () => {},
      }),
    ));
  };

  it("keeps the full session subtitle in the subtitle title", () => {
    const markup = renderHeader();
    expect(markup).toContain('id="sub" title="Driver · Venue · Event · 0 timed laps · 100 m loop · Recorded samples 0.0 Hz"');
  });

  it("keeps the Trackside Live link and established label in the header", () => {
    const markup = renderHeader();

    expect(markup).toContain('href="/trackside-live"');
    expect(markup).toContain("← Trackside Live");
  });

  it("keeps the Trackside Live link inside the empty-viewer welcome card", () => {
    const markup = renderToStaticMarkup(createElement(EmptyViewer, { onDb: () => {}, onJson: () => {}, onCache: () => {}, input: null }));
    expect(markup).toMatch(/class="welcome"[\s\S]*href="\/trackside-live"[\s\S]*Give LAPDOG a lap to follow/);
  });
});
