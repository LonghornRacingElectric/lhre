/** Auto-generated lap labels ("Lap 3", "Manual 4"). Custom labels are left alone. */
const AUTO = /^(Lap|Manual) \d+$/;

/** Number auto-labelled laps by position so deleting a lap leaves no gap or duplicate. */
export function renumberLaps<T extends { label: string }>(laps: readonly T[]): T[] {
  return laps.map((lap, i) => {
    const m = AUTO.exec(lap.label);
    const label = m ? `${m[1]} ${i + 1}` : lap.label;
    return label === lap.label ? lap : { ...lap, label };
  });
}
