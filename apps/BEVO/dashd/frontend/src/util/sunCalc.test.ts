import { computeSunWindow, effectiveAutoTheme } from './sunCalc';

// Times from the NOAA solar calculator for Austin, in local time.
test.each([
  ['2026-03-20', '07:34:00-05:00', '19:42:00-05:00'],
  ['2026-06-21', '06:29:00-05:00', '20:36:00-05:00'],
  ['2026-12-21', '07:23:00-06:00', '17:36:00-06:00'],
])('sunrise and sunset in Austin on %s', (day, sunrise, sunset) => {
  const sun = computeSunWindow(new Date(`${day}T12:00:00-06:00`));
  const minutesOff = (got: Date | null, want: string) => Math.abs(got!.getTime() - Date.parse(`${day}T${want}`)) / 60_000;
  expect(minutesOff(sun.sunrise, sunrise)).toBeLessThan(3);
  expect(minutesOff(sun.sunset, sunset)).toBeLessThan(3);
});

test('a place with no sunrise has no window', () => {
  const winter = new Date('2026-12-21T12:00:00Z');
  expect(computeSunWindow(winter, 80, 0)).toEqual({ sunrise: null, sunset: null });
});

test.each([
  ['2026-06-21T06:00:00-05:00', 'dark'], ['2026-06-21T06:20:00-05:00', 'light'],
  ['2026-06-21T12:00:00-05:00', 'light'],
  // 19:30 CDT is 00:30 UTC on the next day, and the sun is still up.
  ['2026-06-21T19:30:00-05:00', 'light'], ['2026-06-21T20:45:00-05:00', 'light'],
  ['2026-06-21T21:00:00-05:00', 'dark'], ['2026-06-22T00:00:00-05:00', 'dark'],
  ['2026-12-21T17:45:00-06:00', 'light'], ['2026-12-21T18:00:00-06:00', 'dark'],
])('at %s the dash is %s', (time, theme) => {
  expect(effectiveAutoTheme(new Date(time))).toBe(theme);
});
