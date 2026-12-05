import { expect, it } from "vitest";
import type { LiveSample } from "../../src/lib/trackside/types";
import { observedPowerKw, previousEnergySample, previousGpsSample, vcuEnergyDeltaWh } from "../../src/lib/trackside/readings";

const sample = (t: number, values: Record<string, number> = {}, lat: number | null = null): LiveSample => ({
  t, source: "artemis", values, lat, lon: lat == null ? null : -97,
  speed: null, hv_pack_v: null, hv_c: null, power_kw: null,
});

it("compares actual GPS and energy readings across unrelated pool updates", () => {
  const first = sample(1000, { net_energy: 100, regen_energy: 0 }, 30);
  const pack = sample(1250, { hv_pack_v: 420 });
  const next = sample(2000, { net_energy: 101, regen_energy: 0 }, 30.00001);
  const history = [first, pack];
  expect(previousGpsSample(history, next.t)).toBe(first);
  expect(vcuEnergyDeltaWh(previousEnergySample(history, next.t), next)).toEqual({ outDeltaWh: 1, inDeltaWh: 0 });
  expect(observedPowerKw([...history, next, sample(2250, { hv_pack_v: 421 })])).toBeCloseTo(3.6);
  expect(observedPowerKw([pack])).toBeNull();
});
