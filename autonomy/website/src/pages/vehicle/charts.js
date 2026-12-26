chart('pitch', (el, data) => {
  const rows = data.pitch.filter(r => r.pitch_deg >= 5 && r.pitch_deg <= 9);
  xy(el, {
    x: { label: 'Mount pitch, nose down (°)', min: 4.8, max: 9.2, ticks: [5, 6, 7, 8, 9] },
    y: { label: 'Distance past the nose tip (m, log scale)', log: true, min: 6, max: 130, ticks: [10, 20, 50, 100] },
    series: [
      { name: 'Dense band meets the ground, ±1° body pitch', color: 'a', points: rows.map(r => ({ x: r.pitch_deg, y: r.dense_peak_lands_m, lo: r.peak_at_body_pitch_p1_m, hi: r.peak_at_body_pitch_m1_m, tip: `${r.dense_peak_lands_m} m at ${r.pitch_deg}°\n${r.peak_at_body_pitch_p1_m} to ${r.peak_at_body_pitch_m1_m} m with ±1° body pitch` })) },
      { name: 'Farthest cone with 0.3 points per frame', color: 'm', points: rows.map(r => [r.pitch_deg, r.reach_0p3pt_m]) },
    ],
    refs: [{ x: 7, text: 'design' }],
    table: { head: ['Pitch (°)', 'Dense band lands (m)', 'Body pitched 1° more (m)', 'Body pitched 1° less (m)', 'Reach, 0.3 points/frame (m)'], rows: rows.map(r => [r.pitch_deg, r.dense_peak_lands_m, r.peak_at_body_pitch_p1_m, r.peak_at_body_pitch_m1_m, r.reach_0p3pt_m]) },
  });
});

const layouts = [
  ['One process, pointer hand-off', 0.41, 'none lost', 1.45, 'none lost'],
  ['One process, through the middleware', 0.78, 'none lost', 1.94, 'none lost'],
  ['Two processes, default 0.5 MB segment', 1.43, '7 of 900 lost', 4.41, '49 of 1,349 lost'],
  ['Two processes, 32 MB segment', 1.30, 'none lost', 4.45, 'none lost'],
];
chart('hand', el => hbars(el, {
  legend: [['a', 'LiDAR scan to detector'], ['b', 'Camera image to fusion']], max: 7,
  rows: layouts.map(r => ({ label: r[0], bars: [{ v: r[1], c: 'a', t: `${r[1].toFixed(2)} ms, ${r[2]}` }, { v: r[3], c: 'b', t: `${r[3].toFixed(2)} ms, ${r[4]}` }] })),
}));

const clocks = [
  ['Stock governor', 4.91, 5.38, 6.15, 7.26],
  ['GPU floor 612 MHz', 2.91, 3.40, 6.13, 7.64],
  ['GPU floor 918 MHz', 2.19, 2.44, 6.11, 8.02],
  ['GPU floor 1300 MHz', 1.71, 2.18, 6.12, 9.72],
  ['1300 MHz, never powered off', 1.70, 2.11, 8.87, 9.79],
  ['All clocks at maximum', 1.54, 1.63, 10.07, 10.97],
];
chart('clockms', el => hbars(el, {
  title: 'Inference time, median', max: 6.4,
  rows: clocks.map(r => ({ label: r[0], bars: [{ v: r[1], c: 'c', t: `${r[1].toFixed(2)} ms`, tip: `median ${r[1].toFixed(2)} ms, 99th percentile ${r[2].toFixed(2)} ms\n${r[0]}` }] })),
  table: { head: ['Setting', 'Median (ms)', '99th percentile (ms)', 'Idle (W)', 'At 30 Hz (W)'], rows: clocks },
}));
chart('clockw', el => hbars(el, {
  title: 'Module power', legend: [['m', 'Idle'], ['c', 'At 30 Hz']], max: 14,
  rows: clocks.map(r => ({ label: r[0], bars: [{ v: r[3], c: 'm', t: `${r[3].toFixed(2)} W` }, { v: r[4], c: 'c', t: `${r[4].toFixed(2)} W` }] })),
}));

chart('soak', (el, data) => xy(el, {
  height: 270, x: { label: 'Time since power-on (min)', min: 0, max: 60 }, y: { label: 'Core temperature (°C)', min: 40, max: 70 },
  series: [{ color: 'a', dots: false, points: data.soak.t.map((t, i) => ({ x: t, y: data.soak.T[i], tip: `${data.soak.T[i]} °C\n${fmt(data.soak.pts[i])} points/s` })) }],
  table: null,
}));
chart('power', (el, data) => xy(el, {
  height: 270, x: { label: 'Time (h)', min: 0, max: 3.9, ticks: [0, 1, 2, 3] }, y: { label: 'Module power (W)', min: 0, max: 21 },
  series: [{ color: 'c', dots: false, width: 1.6, points: data.power.map(r => ({ x: r[0] / 60, y: r[4], tip: `${r[4]} W\nGPU and SoC ${r[1]}, CPU ${r[2]}, 5 V ${r[3]}` })) }],
  refs: [{ y: 6.28, text: 'idle, 6.3 W', below: true }],
}));
