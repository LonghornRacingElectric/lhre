import { enrichOrionLiveSample, normalizeLivePayload } from "./live";
import type { LiveSample } from "./types";

type Row = Record<string, unknown>;

const SUBSYSTEM_TABLES = ["dynamics", "controls", "pack", "diagnostics", "thermal"];

const hasLiveValue = (v: unknown) =>
  v !== null && v !== undefined && v !== 0 && !(Array.isArray(v) && v.length === 0) && v !== "";

/**
 * The raw `sensor_data` feed is SPARSE: each Kafka message typically carries only
 * ONE populated subsystem table (mostly `dynamics`, with `pack`/`thermal`/`controls`
 * arriving ~1-in-60). To present a complete car state we merge every message's
 * non-empty tables into a running snapshot, so the last-known HV voltage/temps
 * persist between their (infrequent) updates instead of flashing back to zero.
 */
export function createOrionSnapshot() {
  const merged: Row = {};
  let newCounters = false;

  return {
    merge(decoded: Row) {
      for (const [k, v] of Object.entries(decoded)) {
        if (!(SUBSYSTEM_TABLES.includes(k) && v && typeof v === "object" && !Array.isArray(v))) {
          merged[k] = v; // scalars like time / packetId
          continue;
        }
        const table = v as Row;
        const next: Row = { ...(merged[k] as Row | undefined) };
        for (const [field, val] of Object.entries(table)) {
          if (hasLiveValue(val)) next[field] = val; // keep last-known on empty frames
        }
        // One CAN message has both energy counters. So a 0 beside a real net count
        // is a reading: the car has not used regen yet.
        if (k === "controls" && hasLiveValue(table.netEnergy) && typeof table.regenEnergy === "number") {
          next.regenEnergy = table.regenEnergy;
          newCounters = true;
        }
        merged[k] = next;
      }
    },

    /** The car state now. It has the energy counters only if they arrived since the last call. */
    sample(source: string): LiveSample | null {
      const base = normalizeLivePayload(merged, source);
      if (!base) return null;
      const sample = enrichOrionLiveSample(merged, base);
      if (!newCounters) {
        // These are old counts with a new time. The glitch limit would compare the
        // next count with that time, and then skip real energy.
        delete sample.values.net_energy;
        delete sample.values.regen_energy;
      }
      newCounters = false;
      return sample;
    },
  };
}
