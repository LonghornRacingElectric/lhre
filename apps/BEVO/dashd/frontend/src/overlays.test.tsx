// The lap card, the driver messages and the layouts that trackside draws.
import { screen } from '@testing-library/react';
import { defaultLapCardLayout, LAYOUT_TEMPLATES } from './dashLayout';
import { send, startDash, wait } from './testDash';

const lapDone = { lapNumber: 3, lastLapNumber: 2, lastLapTimeS: 84.36, lastLapEnergyWh: 213.4 };
const card = () => screen.queryByText(/^LAP \d+$/);
const text = () => document.body.textContent ?? '';

describe('lap card', () => {
  test('shows the lap that just closed for 4 s, the time that trackside set', async () => {
    await startDash();
    send();
    expect(card()).toBeNull();
    send({ pacing: lapDone });
    expect(card()).toHaveTextContent('LAP 2');
    expect(screen.getByText('1:24.36')).toBeInTheDocument();
    expect(screen.getByText('213')).toBeInTheDocument();
    wait(3.9);
    expect(card()).not.toBeNull();
    wait(0.1);
    expect(card()).toBeNull();
    send({ pacing: lapDone }); // the same lap again is not news
    expect(card()).toBeNull();
  });

  test.each([
    [undefined, 5], [100, 1], [90_000, 30],
  ])('with a card time of %s ms it stays for %d s', async (lapCardMs, seconds) => {
    await startDash();
    send({ mqtt: { lapCardMs } });
    send({ mqtt: { lapCardMs }, pacing: lapDone });
    wait(seconds - 0.1);
    expect(card()).not.toBeNull();
    wait(0.1);
    expect(card()).toBeNull();
  });

  test('does not show an old lap when the browser starts again', async () => {
    await startDash();
    send({ pacing: lapDone });
    expect(card()).toBeNull();
    send({ pacing: { ...lapDone, lastLapNumber: 3 } });
    expect(card()).toHaveTextContent('LAP 3');
  });

  test('shows lap 1 of a new session', async () => {
    await startDash();
    send({ pacing: { ...lapDone, lastLapNumber: 9 } });
    send({ pacing: { lastLapNumber: null } });
    send({ pacing: { ...lapDone, lastLapNumber: 1 } });
    expect(card()).toHaveTextContent('LAP 1');
  });

  test('a count that goes down is not a new lap', async () => {
    await startDash();
    send({ pacing: { ...lapDone, lastLapNumber: 9 } });
    send({ pacing: { ...lapDone, lastLapNumber: 8 } });
    expect(card()).toBeNull();
  });

  test('keeps the numbers of the finished lap while the car drives on', async () => {
    const layout = LAYOUT_TEMPLATES.find((t) => t.id === 'delta')!.build();
    await startDash();
    send({ layout });
    send({ layout, pacing: { ...lapDone, budgetDeltaWh: 12 }, mqtt: { lapDelta: -0.42 } });
    expect(screen.getByText('▼ -0.42')).toBeInTheDocument();
    expect(screen.getByText('▲ +12')).toBeInTheDocument();
    send({ layout, pacing: { ...lapDone, budgetDeltaWh: 99 }, mqtt: { lapDelta: 1.5 } });
    expect(screen.getByText('▼ -0.42')).toBeInTheDocument();
    expect(screen.getByText('▲ +12')).toBeInTheDocument();
  });

  test.each([[{}], [{ widgets: [] }], [{ widgets: 'none' }], ['text'], [null]])(
    'uses its own card when the layout is %j', async (layout) => {
      await startDash();
      send({ layout });
      send({ layout, pacing: lapDone });
      expect(card()).toHaveTextContent('LAP 2');
    });

  test('the starting layout shows the same three numbers as the card of the dash', async () => {
    const layout = defaultLapCardLayout();
    await startDash();
    send({ layout });
    send({ layout, pacing: lapDone });
    for (const value of ['2', '1:24.36', '213']) expect(screen.getByText(value)).toBeInTheDocument();
  });
});

describe('driver message', () => {
  const message = (extra: object = {}) => ({ id: 'm', label: 'Box', text: 'BOX NOW', icon: 'warning', color: '#ff4d4f', durationS: 0, ...extra });
  const panel = () => screen.getByText('BOX NOW').parentElement!.style;

  test.each(['driving', 'park', 'shutdown', 'settings'])('covers the %s screen until dashd takes it away', async (screenOverride) => {
    await startDash();
    send({ screenOverride, message: message({ subtext: 'Tyres' }) });
    expect(screen.getByText('BOX NOW')).toBeInTheDocument();
    expect(screen.getByText('Tyres')).toBeInTheDocument();
    send({ screenOverride });
    expect(screen.queryByText('BOX NOW')).toBeNull();
  });

  test('is above the lap card', async () => {
    await startDash();
    send();
    send({ pacing: lapDone, message: message() });
    const layer = (el: HTMLElement) => Number(el.closest<HTMLElement>('[style*="z-index: 1"]')!.style.zIndex);
    expect(layer(screen.getByText('BOX NOW'))).toBeGreaterThan(layer(card()!));
  });

  test.each([
    ['#000000', 'rgb(255, 255, 255)'], ['#ff4d4f', 'rgb(255, 255, 255)'],
    ['#ffffff', 'rgb(11, 12, 14)'], ['#5cb87a', 'rgb(11, 12, 14)'], ['#f2c14e', 'rgb(11, 12, 14)'],
  ])('on %s the text is %s, so that the driver can read it', async (color, ink) => {
    await startDash();
    send({ message: message({ color }) });
    expect(panel().color).toBe(ink);
  });

  test('a longer text is smaller', async () => {
    await startDash();
    const sizes = [10, 11, 16, 17, 24, 25].map((n) => {
      send({ message: message({ text: 'X'.repeat(n) }) });
      return parseInt(screen.getByText('X'.repeat(n)).style.fontSize, 10);
    });
    expect(sizes).toEqual([...sizes].sort((a, b) => b - a));
    expect(sizes[5]).toBeLessThan(sizes[0]);
  });
});

describe('a layout from trackside', () => {
  const at = { x: 10, y: 20, w: 300, h: 100 };
  const value = (extra: object) => ({ id: 'v', type: 'value', bind: 'can.soc', format: 'pct', fontSize: 40, color: 'auto', ...at, ...extra });
  const drivingLayout = (...widgets: (object | null)[]) => ({ version: 1, name: 'Test', background: 'auto', widgets });
  /** Show one widget on the driving screen, with these car values. */
  const show = async (widget: object, can: object = {}, more: object = {}) => {
    await startDash();
    send({ drivingLayout: drivingLayout(widget), can, ...more });
  };

  test('replaces the driving screen and the park screen, each with its own', async () => {
    await startDash();
    const layouts = {
      drivingLayout: drivingLayout({ id: 'a', type: 'text', text: 'MY DRIVE', fontSize: 20, color: 'auto', ...at }),
      parkLayout: drivingLayout({ id: 'b', type: 'text', text: 'MY PARK', fontSize: 20, color: 'auto', ...at }),
    };
    send(layouts);
    expect(text()).toContain('MY DRIVE');
    expect(screen.queryByText('MPH')).toBeNull();
    send({ ...layouts, can: { prndl: 'P' } });
    expect(text()).toContain('MY PARK');
    expect(screen.queryByText('CELL VOLTAGE')).toBeNull();
  });

  test('puts a widget where the editor put it', async () => {
    await show({ id: 'a', type: 'text', text: 'HERE', fontSize: 20, color: '#112233', ...at });
    const label = screen.getByText('HERE');
    expect(label.style.color).toBe('rgb(17, 34, 51)');
    expect(label.parentElement!.style).toMatchObject({ left: '10px', top: '20px', width: '300px', height: '100px' });
  });

  test.each([
    ['int', 78.6, '79'], ['float1', 78.64, '78.6'], ['float2', 78.646, '78.65'],
    ['laptime', 84.36, '1:24.36'], ['laptime', 9.5, '0:09.50'], ['wh', 213.4, '213'],
    ['whSigned', 12.4, '+12'], ['whSigned', -12.4, '-12'], ['kwh', 4120, '4.12'], ['kw', 45, '45.0'],
    ['pct', 78.4, '78'], ['temp', 41.25, '41.3'], ['volt', 3.75, '3.8'], ['amp', 9.5, '9.5'],
    ['mph', 59.99, '60'], ['raw', 1.25, '1.25'], ['bool', true, 'ON'], ['bool', false, 'OFF'],
    ['int', null, '--'], ['bool', null, '--'],
  ])('writes a %s value %s as %s', async (format, soc, expected) => {
    await show(value({ format }), { soc });
    expect(text()).toBe(expected);
  });

  test.each([
    ['pct', 78.456, 2, '78.46'], ['kwh', 4120, 1, '4.1'], ['whSigned', 12.44, 1, '+12.4'],
    ['int', 78.6, 0, '79'], ['laptime', 84.36, 0, '1:24.36'], ['float1', 1.5, 9, '1.500000'],
  ])('writes a %s value %d with %d decimals as %s, as the editor shows it', async (format, soc, decimals, expected) => {
    await show(value({ format, decimals }), { soc });
    expect(text()).toBe(expected);
  });

  test('writes a name for a number that has one', async () => {
    const valueMap = { 1: 'ACCEL', 4: 'ENDUR' };
    await show(value({ bind: 'can.eventMode', format: 'int', valueMap }), { eventMode: 4 });
    expect(text()).toBe('ENDUR');
    send({ drivingLayout: drivingLayout(value({ bind: 'can.eventMode', format: 'int', valueMap })), can: { eventMode: 2 } });
    expect(text()).toBe('2');
  });

  test('changes color past a limit, and the last rule wins', async () => {
    const thresholds = [{ cmp: 'lt', value: 20, color: '#ffff00' }, { cmp: 'lt', value: 10, color: '#ff0000' }, { cmp: 'gt', value: 90, color: '#0000ff' }];
    const layout = drivingLayout(value({ thresholds, color: '#ffffff' }));
    await startDash();
    const color = (soc: number | null) => {
      send({ drivingLayout: layout, can: { soc } });
      return screen.getByText(soc === null ? '--' : String(soc)).style.color;
    };
    expect([50, 20, 19, 10, 9, 90, 91, null].map(color)).toEqual([
      'rgb(255, 255, 255)', 'rgb(255, 255, 255)', 'rgb(255, 255, 0)', 'rgb(255, 255, 0)', 'rgb(255, 0, 0)',
      'rgb(255, 255, 255)', 'rgb(0, 0, 255)', 'rgb(255, 255, 255)']);
  });

  const delta = (extra: object = {}) => ({ id: 'd', type: 'delta', bind: 'mqtt.lapDelta', format: 'float2', fontSize: 40, ...at, ...extra });
  test.each([
    [{}, -0.5, '-0.50', 'rgb(46, 224, 106)'], [{}, 0.5, '+0.50', 'rgb(255, 77, 79)'],
    [{ goodSign: 'positive' }, 0.5, '+0.50', 'rgb(46, 224, 106)'],
    [{ goodSign: 'positive' }, -0.5, '-0.50', 'rgb(255, 77, 79)'],
    [{ format: 'whSigned' }, 12, '+12', 'rgb(255, 77, 79)'], [{ format: 'whSigned', showSign: false }, 12, '12', 'rgb(255, 77, 79)'],
    [{ showSign: false, showArrow: true }, 0.5, '▲ 0.50', 'rgb(255, 77, 79)'],
    [{ showArrow: true }, 0, '0.00', 'rgb(106, 99, 92)'],
  ])('a delta with %j and %d reads %s', async (extra, lapDelta, expected, color) => {
    await show(delta(extra), {}, { mqtt: { lapDelta } });
    expect(text()).toBe(expected);
    expect(screen.getByText(expected).style.color).toBe(color);
  });

  const barFill = () => Array.from(document.querySelectorAll<HTMLElement>('div')).pop()!.style;
  const bar = (extra: object) => ({ id: 'b', type: 'bar', bind: 'can.power', min: -80, max: 80, color: '#d97757', ...at, ...extra });
  test.each([
    [{ min: 0 }, 20, 0, 25, 'rgb(217, 119, 87)'], [{ min: 0 }, 200, 0, 100, 'rgb(217, 119, 87)'],
    [{ min: 0 }, -5, 0, 0, 'rgb(217, 119, 87)'],
    [{ bidirectional: true }, 40, 50, 25, 'rgb(217, 119, 87)'],
    [{ bidirectional: true }, -40, 25, 25, 'rgb(46, 224, 106)'],
    [{ bidirectional: true, signColored: true }, 40, 50, 25, 'rgb(255, 77, 79)'],
    [{ bidirectional: true, signColored: true, goodSign: 'positive' }, 40, 50, 25, 'rgb(46, 224, 106)'],
  ])('a bar with %j at %d kW fills from %d%% for %d%%', async (extra, power, left, width, color) => {
    await show(bar(extra), { power });
    expect(parseFloat(barFill().left)).toBeCloseTo(left);
    expect(parseFloat(barFill().width)).toBeCloseTo(width);
    expect(barFill().background).toBe(color);
  });

  const gauge = (extra: object = {}) => ({ id: 'g', type: 'gauge', bind: 'can.power', min: 0, max: 80, format: 'kw', ...at, ...extra });
  /** The start and the length of the colored arc, as parts of the full arc. */
  const arc = () => {
    const path = document.querySelectorAll('path')[1];
    const dashes = path.getAttribute('stroke-dasharray')!.split(' ').map(Number);
    if (dashes.length === 2) return [0, 1 - Number(path.getAttribute('stroke-dashoffset')) / dashes[0]];
    const full = dashes[1] + dashes[2] + dashes[3];
    return [dashes[1] / full, dashes[2] / full];
  };
  test.each([
    [{}, 20, 0, 0.25], [{}, 100, 0, 1], [{}, -5, 0, 0],
    [{ min: -80, mode: 'bidirectional' }, 40, 0.5, 0.25],
    [{ min: -80, mode: 'bidirectional' }, -40, 0.25, 0.25],
  ])('a gauge with %j at %d kW fills from %d for %d of its arc', async (extra, power, start, length) => {
    await show(gauge(extra), { power });
    expect(arc()[0]).toBeCloseTo(start);
    expect(arc()[1]).toBeCloseTo(length);
    expect(text()).toBe(power.toFixed(1));
  });

  test('drops a widget that it cannot draw and keeps the rest', async () => {
    await startDash();
    send({ drivingLayout: drivingLayout(
      { id: 'x', type: 'video', ...at }, { type: 'text', text: 'NO ID', ...at }, null,
      { id: 'y', type: 'text', text: 'NO PLACE' }, { id: 'z', type: 'text', text: 'NO Y', x: 1 },
      { id: 'a', type: 'text', text: 'GOOD', fontSize: 20, color: 'auto', ...at },
    ) });
    expect(text()).toBe('GOOD');
  });

  test('a value that the car does not have reads as a dash', async () => {
    await show(value({ bind: 'lapCard.timeS.oops', format: 'int' }));
    expect(text()).toBe('--');
  });

  test('uses the color for the theme', async () => {
    localStorage.setItem('dashd.settings', JSON.stringify({ theme: 'light' }));
    const widget = value({ colorLight: '#010203', colorDark: '#040506' });
    await show(widget);
    send({ drivingLayout: drivingLayout(widget) });
    expect(screen.getByText('78').style.color).toBe('rgb(1, 2, 3)');
  });
});
