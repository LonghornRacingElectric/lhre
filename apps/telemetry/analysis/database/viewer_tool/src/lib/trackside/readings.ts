import type { LiveSample } from "./types";

// Faster than this, a step in the VCU energy counters is a glitch (a frame read
// as 0, then the real count again), not driving. LAPDOG uses the same limit.
export const MAX_COUNTER_KW = 200;

// Unrelated pool updates must not replace the previous GPS or energy reading.
export function previousGpsSample(samples: readonly LiveSample[], before: number) {
  for (let i = samples.length - 1; i >= 0; i--) {
    const sample = samples[i];
    if (sample.t < before && sample.lat != null && sample.lon != null) return sample;
  }
  return null;
}

export function previousEnergySample(samples: readonly LiveSample[], before = Infinity) {
  for (let i = samples.length - 1; i >= 0; i--) {
    const sample = samples[i];
    if (sample.t < before && Number.isFinite(sample.values.net_energy) && Number.isFinite(sample.values.regen_energy)) return sample;
  }
  return null;
}

export function vcuEnergyDeltaWh(previous: LiveSample | null, sample: LiveSample) {
  if (!previous) return { outDeltaWh: 0, inDeltaWh: 0 };
  const prevNet = previous.values.net_energy;
  const prevRegen = previous.values.regen_energy;
  const curNet = sample.values.net_energy;
  const curRegen = sample.values.regen_energy;
  if (![prevNet, prevRegen, curNet, curRegen].every(Number.isFinite)) return { outDeltaWh: 0, inDeltaWh: 0 };
  const outDeltaWh = Math.max(0, (curNet - prevNet) + (curRegen - prevRegen));
  const inDeltaWh = Math.max(0, curRegen - prevRegen);
  const capWh = (MAX_COUNTER_KW * 1000 * Math.max(500, sample.t - previous.t)) / 3_600_000;
  if (outDeltaWh > capWh || inDeltaWh > capWh) return { outDeltaWh: 0, inDeltaWh: 0 };
  return { outDeltaWh, inDeltaWh };
}

export function observedPowerKw(samples: readonly LiveSample[]) {
  const current = previousEnergySample(samples);
  const previous = current && previousEnergySample(samples, current.t);
  if (!current || !previous) return null;
  const { outDeltaWh, inDeltaWh } = vcuEnergyDeltaWh(previous, current);
  if (outDeltaWh === 0 && inDeltaWh === 0) return null;
  return (outDeltaWh - inDeltaWh) * 3.6 / ((current.t - previous.t) / 1000);
}
