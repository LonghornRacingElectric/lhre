import type { LiveSample } from "./types";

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
  return {
    outDeltaWh: Math.max(0, (curNet - prevNet) + (curRegen - prevRegen)),
    inDeltaWh: Math.max(0, curRegen - prevRegen),
  };
}

export function observedPowerKw(samples: readonly LiveSample[]) {
  const current = previousEnergySample(samples);
  const previous = current && previousEnergySample(samples, current.t);
  if (!current || !previous) return null;
  const { outDeltaWh, inDeltaWh } = vcuEnergyDeltaWh(previous, current);
  if (outDeltaWh === 0 && inDeltaWh === 0) return null;
  return (outDeltaWh - inDeltaWh) * 3.6 / ((current.t - previous.t) / 1000);
}
