import { expect, it } from "vitest";
import { normalizeLivePayload } from "../../src/lib/motec/live";
import { observedPowerKw } from "../../src/lib/trackside/readings";

it("calculates drive and regenerative power between energy reports despite unrelated traffic", () => {
  const start = Date.UTC(2026, 10, 12, 12);
  const reading = (seconds: number, values: Record<string, number>) =>
    normalizeLivePayload({ time: start + seconds * 1000, ...values }, "orion")!;
  const history = [
    reading(0, { net_energy: 100, regen_energy: 0 }),
    reading(5, { hv_pack_v: 420 }),
    reading(10, { net_energy: 106, regen_energy: 4 }),
    reading(12, { hv_pack_v: 421 }),
  ];
  // Six net Wh over ten seconds: unrelated reports must not shorten the interval.
  expect(observedPowerKw(history)).toBeCloseTo(2.16);
  history.push(reading(20, { net_energy: 102, regen_energy: 8 }));
  expect(observedPowerKw(history)).toBeCloseTo(-1.44);
});
