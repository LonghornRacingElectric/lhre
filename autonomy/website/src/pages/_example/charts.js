chart('lines', (el, data) => xy(el, {
  x: { label: 'Time (s)' }, y: { label: 'Position error (m)' },
  series: [
    { name: 'With the clock check', color: 'a', points: data.error.map(r => [r.t, r.on]) },
    { name: 'Without', color: 'b', points: data.error.map(r => [r.t, r.off]) },
  ],
  refs: [{ x: 12, text: 'clock step' }, { y: .5, text: 'limit' }],
}));
chart('dist', el => hist(el, { title: 'Latency', x: { label: 'ms' }, series: [{ values: Array.from({ length: 400 }, (_, i) => 40 + 9 * Math.sin(i * 1.7) + (i % 13)) }] }));
chart('bars', el => hbars(el, { title: 'CPU', legend: [['m', 'Python'], ['a', 'C++']], rows: [
  { label: 'Detector', bars: [{ v: 1.4, c: 'm', t: '1.40 cores' }, { v: .22, c: 'a', t: '0.22 cores' }] },
  { label: 'EKF', bars: [{ v: .3, c: 'm', t: '0.30 cores' }, { v: .05, c: 'a', t: '0.05 cores' }] }] }));
