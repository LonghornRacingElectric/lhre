import { expect, it } from "vitest";
import { enrichOrionLiveSample, normalizeLivePayload } from "../../src/lib/motec/live";
import { createOrionSnapshot } from "../../src/lib/motec/orionSnapshot";
import { energyTrace, observedPowerKw, previousEnergySample, vcuEnergyDeltaWh } from "../../src/lib/trackside/readings";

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

// The shapes that the live feeds send: the gateway keeps the CAN spec's
// snake_case names, and the decoded protobuf frames use camelCase.
const start = Date.UTC(2026, 9, 17, 20);
const artemis = (seconds: number, net_energy: number, regen_energy: number) =>
  normalizeLivePayload({ time: start + seconds * 1000, controls: { net_energy, regen_energy } }, "artemis")!;
const orion = (seconds: number, netEnergy: number, regenEnergy: number) => {
  const payload = { time: start + seconds * 1000, controls: { netEnergy, regenEnergy } };
  return enrichOrionLiveSample(payload, normalizeLivePayload(payload, "orion")!);
};

it.each([["artemis", artemis], ["orion", orion]])("counts lap energy from native %s frames", (_car, reading) => {
  const samples = [reading(0, 1099, 18), reading(1, 1103, 20)];
  expect(previousEnergySample(samples, samples[1].t)).toBe(samples[0]);
  // Net use rises by 4 Wh after 2 Wh of regen, so the drive took 6 Wh.
  expect(vcuEnergyDeltaWh(samples[0], samples[1])).toEqual({ outDeltaWh: 6, inDeltaWh: 2 });
  expect(observedPowerKw(samples)).toBeCloseTo(14.4);
});

it("keeps energy missing when a native frame does not carry it", () => {
  const sample = normalizeLivePayload({ time: start, controls: { motor_speed: 100 } }, "artemis")!;
  expect(sample.values).not.toHaveProperty("net_energy");
  expect(sample.values).not.toHaveProperty("regen_energy");
});

it("skips a glitch in the energy counters", () => {
  // One frame reads 0, then the real count comes back. The return step is not 1400 Wh of driving.
  const samples = [artemis(0, 1400, 20), artemis(0.5, 0, 0), artemis(1, 1401, 20), artemis(1.5, 1402, 20)];
  const outWh = samples.slice(1).reduce((sum, sample, i) => sum + vcuEnergyDeltaWh(samples[i], sample).outDeltaWh, 0);
  expect(outWh).toBeCloseTo(1);
});

it("counts hard driving below the glitch limit", () => {
  // The limit of 200 kW is 55.6 Wh in 1 s.
  expect(vcuEnergyDeltaWh(artemis(0, 1000, 0), artemis(1, 1055.2, 0)).outDeltaWh).toBeCloseTo(55.2);
  expect(vcuEnergyDeltaWh(artemis(0, 1000, 0), artemis(1, 1055.9, 0)).outDeltaWh).toBe(0);
});

it("draws the same energy as the lap total when some frames have no counters", () => {
  const other = (seconds: number) => normalizeLivePayload({ time: start + seconds * 1000, pack: { hv_pack_v: 420 } }, "artemis")!;
  const samples = [other(0), artemis(1, 1000, 10), other(2), artemis(3, 1004, 11), other(4), artemis(5, 1010, 11)];
  const trace = energyTrace(samples, 60);
  expect(trace.map((point) => point.t)).toEqual(samples.map((sample) => sample.t));
  expect(trace.map((point) => point.energyWh)).toEqual([0, 0, 0, 4, 4, 10]);
  expect(trace.at(-1)).toMatchObject({ energyOutWh: 11, energyInWh: 1 });
  // A short window starts from its own first reading.
  expect(energyTrace(samples, 2).at(-1)?.energyWh).toBe(6);
  expect(energyTrace([], 60)).toEqual([]);
});

it("takes the power over at least half a second", () => {
  // 1 Wh each 100 ms is 36 kW. The last two frames came 20 ms apart, which alone would be 180 kW.
  const samples = [0, 1, 2, 3, 4, 5, 6].map((i) => artemis(i / 10, 1000 + i, 0));
  samples.push(artemis(0.62, 1007, 0));
  expect(observedPowerKw(samples)).toBeCloseTo((6 * 3.6) / 0.52);
  expect(observedPowerKw(samples.slice(0, 5))).toBeNull();
});

// The raw Orion feed sends one group of values in each frame, and 0 for a value that is not set.
const wh = (samples: NonNullable<ReturnType<ReturnType<typeof createOrionSnapshot>["sample"]>>[]) =>
  energyTrace(samples, 600).at(-1)?.energyOutWh;
const replay = (frames: [number, Record<string, unknown>][]) => {
  const snapshot = createOrionSnapshot();
  return frames.map(([seconds, tables]) => {
    snapshot.merge({ time: start + seconds * 1000, ...tables });
    return snapshot.sample("orion")!;
  });
};

it("counts raw Orion energy before the car has used regen", () => {
  const samples = replay([
    [0, { controls: { netEnergy: 100, regenEnergy: 0 } }],
    [1, { controls: { netEnergy: 104, regenEnergy: 0 } }],
  ]);
  expect(wh(samples)).toBe(4);
});

it("counts raw Orion energy when other frames come between two counts", () => {
  const other = (seconds: number): [number, Record<string, unknown>] => [seconds, { dynamics: { gpsSpeed: 20 } }];
  const samples = replay([
    [0, { controls: { netEnergy: 1000, regenEnergy: 10 } }],
    other(0.5), other(1), other(1.5), other(1.9),
    [2, { controls: { netEnergy: 1040, regenEnergy: 10 } }], // 72 kW
    other(2.1),
    [2.6, { controls: { netEnergy: 1042, regenEnergy: 10 } }],
  ]);
  expect(wh(samples)).toBe(42);
  // The other values of the car stay in each sample.
  expect(samples[5].speed).toBe(20);
});

it("does not start at 0 when a raw Orion frame has no counters", () => {
  const samples = replay([
    [0, { controls: { netEnergy: 0, regenEnergy: 0, motorSpeed: 50 } }],
    [60, { controls: { netEnergy: 1400, regenEnergy: 20 } }],
    [61, { controls: { netEnergy: 0, regenEnergy: 0, motorSpeed: 50 } }],
    [62, { controls: { netEnergy: 1403, regenEnergy: 20 } }],
  ]);
  expect(wh(samples)).toBe(3);
});

it("keeps the last value of a raw Orion field when a frame has 0 for it", () => {
  const samples = replay([[0, { pack: { hvPackV: 420, hvC: 50 } }], [1, { pack: { hvPackV: 0, hvC: 60 } }]]);
  expect(samples[1]).toMatchObject({ hv_pack_v: 420, hv_c: 60 });
});

it("keeps energy that came in a frame between two samples", () => {
  const snapshot = createOrionSnapshot();
  snapshot.merge({ time: start, controls: { netEnergy: 500, regenEnergy: 5 } });
  snapshot.merge({ time: start + 50, dynamics: { gpsSpeed: 20 } });
  expect(snapshot.sample("orion")!.values).toMatchObject({ net_energy: 500, regen_energy: 5 });
  expect(snapshot.sample("orion")!.values).not.toHaveProperty("net_energy");
});
