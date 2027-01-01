import type { LiveSample } from "./types";

// Faster than this, a step in the VCU energy counters is a glitch (a frame read
// as 0, then the real count again), not driving. LAPDOG uses the same limit.
export const MAX_COUNTER_KW = 200;

// Frame times are not exact, so a shorter time between two readings says little.
const MIN_STEP_MS = 500;

// Unrelated pool updates must not replace the previous GPS or energy reading.
export function previousGpsSample(samples: readonly LiveSample[], before: number) {
  for (let i = samples.length - 1; i >= 0; i--) {
    const sample = samples[i];
    if (sample.t < before && sample.lat != null && sample.lon != null) return sample;
  }
  return null;
}

function hasEnergy(sample: LiveSample) {
  return Number.isFinite(sample.values.net_energy) && Number.isFinite(sample.values.regen_energy);
}

export function previousEnergySample(samples: readonly LiveSample[], before = Infinity) {
  for (let i = samples.length - 1; i >= 0; i--) {
    const sample = samples[i];
    if (sample.t < before && hasEnergy(sample)) return sample;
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
  // A step gets at least MIN_STEP_MS (27.8 Wh). A frame read as 0 steps by the full
  // count, which is far more than that.
  const capWh = (MAX_COUNTER_KW * 1000 * Math.max(MIN_STEP_MS, sample.t - previous.t)) / 3_600_000;
  if (outDeltaWh > capWh || inDeltaWh > capWh) return { outDeltaWh: 0, inDeltaWh: 0 };
  return { outDeltaWh, inDeltaWh };
}

export function observedPowerKw(samples: readonly LiveSample[]) {
  const current = previousEnergySample(samples);
  // At 10 Hz, one step of 1 Wh is 36 kW, and two late frames look like a peak.
  const previous = current && previousEnergySample(samples, current.t - MIN_STEP_MS + 1);
  if (!current || !previous) return null;
  const { outDeltaWh, inDeltaWh } = vcuEnergyDeltaWh(previous, current);
  if (outDeltaWh === 0 && inDeltaWh === 0) return null;
  return (outDeltaWh - inDeltaWh) * 3.6 / ((current.t - previous.t) / 1000);
}

// Energy use over the last `windowS` seconds, for the chart. A frame without the
// counters adds a point but no energy, so the next reading spans the gap.
export function energyTrace(samples: readonly LiveSample[], windowS: number) {
  const lastT = samples.at(-1)?.t;
  if (!lastT) return [];
  const startT = lastT - windowS * 1000;
  const windowSamples = samples.filter((sample) => sample.t >= startT);
  if (!windowSamples.length) return [];
  let energyOutWh = 0;
  let energyInWh = 0;
  let previous: LiveSample | null = null;
  return windowSamples.map((sample) => {
    const { outDeltaWh, inDeltaWh } = vcuEnergyDeltaWh(previous, sample);
    energyOutWh += outDeltaWh;
    energyInWh += inDeltaWh;
    if (hasEnergy(sample)) previous = sample;
    return { t: sample.t, energyWh: energyOutWh - energyInWh, energyOutWh, energyInWh };
  });
}
