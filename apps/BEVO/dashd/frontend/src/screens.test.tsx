// Which screen the dash shows, and what the pit crew and the driver read on it.
import { fireEvent, screen } from '@testing-library/react';
import { reading, send, startDash, wait } from './testDash';
import { SHUTDOWN_NAMES } from './types/DashData';

const shown = () =>
  document.querySelector('.settings-screen') ? 'settings'
    : document.querySelector('.shutdown-container') ? 'shutdown'
      : document.querySelector('.pit-container') ? 'park'
        : screen.queryByText('MPH') ? 'driving' : 'nothing';
const enter = () => fireEvent.keyDown(window, { key: 'Enter' });
const row = (label: string) => screen.getByText(label).parentElement!;
const card = (title: string) => {
  const section = screen.getByText(title).parentElement!;
  return Array.from(section.querySelectorAll('.diag-row')).map((r) => r.textContent);
};

describe('which screen shows', () => {
  test('follows the shifter', async () => {
    await startDash();
    send({ can: { prndl: 'P' } });
    expect(shown()).toBe('park');
    send({ can: { prndl: 'D' } });
    expect(shown()).toBe('driving');
  });

  test('a lost gear value does not move the driver to another screen', async () => {
    await startDash();
    send({ can: { prndl: 'P' } });
    send({ can: { prndl: null } });
    expect(shown()).toBe('park');
  });

  test('Enter goes through every screen, and a new frame in the same gear does not undo it', async () => {
    await startDash();
    send();
    for (const next of ['park', 'shutdown', 'settings', 'driving']) {
      enter();
      send();
      expect(shown()).toBe(next);
    }
  });

  test('trackside can force a screen, and the dash then goes back', async () => {
    await startDash();
    for (const name of ['park', 'shutdown', 'settings', 'driving']) {
      send({ screenOverride: name });
      expect(shown()).toBe(name);
    }
    send({ screenOverride: 'shutdown' });
    send();
    expect(shown()).toBe('driving');
    send({ screenOverride: 'a name we do not know' });
    expect(shown()).toBe('driving');
  });
});

describe('park screen', () => {
  const park = (can: object = {}) => send({ can: { prndl: 'P', ...can } });

  test('shows every value for the pit crew', async () => {
    await startDash();
    park();
    expect(card('DRIVER INPUTS')).toEqual(['APPS62.5%', 'BPPS1.5%', 'Bias F50%', 'Brk F/R12 / 9psi']);
    expect(card('CELL VOLTAGE')).toEqual(['Max3.750V', 'Min3.500V', 'Δ Spread250mV']);
    // Drive is what left the pack: net plus regen.
    expect(card('ENERGY · VCU')).toEqual(['Net4.12kWh', 'Drive4.74kWh', 'Regen615Wh']);
    expect(card('CELL TEMP')).toEqual(['Max44°C', 'Avg41°C', 'Min38°C']);
    expect(card('POWERTRAIN')).toEqual(['Motor64°C', 'Inv52°C', 'Cool39°C']);
    expect(reading('SoE')).toBe('78%');
    expect(reading('HV V')).toBe('451.5V');
    expect(reading('HV A')).toBe('101.0A');
    expect(reading('LV V')).toBe('25.5V');
    expect(reading('LV A')).toBe('9.5A');
    expect(reading('Pack')).toBe('45.0kW');
    expect(screen.getByText('SYSTEM OK')).toBeInTheDocument();
    expect(screen.getByText('NONE')).toBeInTheDocument();
  });

  test('names the faults that are active', async () => {
    await startDash();
    const shutdown = SHUTDOWN_NAMES.map((name) => name !== 'IMD' && name !== 'BSPD');
    park({ shutdown });
    expect(screen.getByText('2 ACTIVE')).toBeInTheDocument();
    expect(screen.getByText('IMD')).toBeInTheDocument();
    expect(screen.getByText('BSPD')).toBeInTheDocument();
    expect(screen.queryByText('SYSTEM OK')).toBeNull();
    expect(screen.queryByText('BMS')).toBeNull();
  });

  test('says how many faults do not fit', async () => {
    await startDash();
    park({ shutdown: SHUTDOWN_NAMES.map(() => false) });
    expect(screen.getByText('10 ACTIVE')).toBeInTheDocument();
    expect(screen.getByText('LEG 4')).toBeInTheDocument();
    expect(screen.queryByText('BMS')).toBeNull();
    expect(screen.getByText('+6 more')).toBeInTheDocument();
    park({ shutdown: SHUTDOWN_NAMES.map((_, i) => i >= 4) });
    expect(screen.queryByText(/more/)).toBeNull();
  });

  test('does not claim the car is OK with no fault data', async () => {
    await startDash();
    park({ shutdown: null });
    expect(screen.queryByText('SYSTEM OK')).toBeNull();
    expect(screen.queryByText('NONE')).toBeNull();
  });

  test.each([
    [0.05, ''], [0.051, 'warn'], [0.1, 'warn'], [0.101, 'bad'],
  ])('cell spread %d V is marked "%s"', async (cellVSpread, mark) => {
    await startDash();
    park({ cellVSpread });
    const classes = row('Δ Spread').querySelector('.diag-value')!.classList;
    expect([classes.contains('warn'), classes.contains('bad')]).toEqual([mark === 'warn', mark === 'bad']);
  });

  test.each([
    [60, ''], [61, 'warn'], [80, 'warn'], [81, 'bad'],
  ])('motor at %d °C is marked "%s"', async (motorTemp, mark) => {
    await startDash();
    park({ motorTemp });
    const classes = row('Motor').querySelector('.diag-value')!.classList;
    expect([classes.contains('warn'), classes.contains('bad')]).toEqual([mark === 'warn', mark === 'bad']);
  });
});

describe('shutdown screen', () => {
  const cell = (name: string) => screen.getByText(name).closest('.shutdown-item')!;

  test.each(SHUTDOWN_NAMES.map((name, i) => [name, i] as const))('only %s turns red when it opens', async (name, i) => {
    await startDash();
    send({ screenOverride: 'shutdown', can: { shutdown: SHUTDOWN_NAMES.map((_, k) => k !== i) } });
    expect(cell(name)).toHaveClass('status-bad');
    expect(document.querySelectorAll('.status-bad')).toHaveLength(1);
    expect(document.querySelectorAll('.status-good')).toHaveLength(9);
  });

  test('items that are not on CAN never read as good', async () => {
    await startDash();
    send({ screenOverride: 'shutdown' });
    for (const name of ['TSMS', 'MSD HVIL', 'BOTS', 'L-ESTOP', 'R-ESTOP', 'D-ESTOP']) {
      expect(cell(name)).toHaveClass('status-unknown');
      expect(cell(name)).toHaveTextContent('Awaiting firmware');
    }
  });

  test('is all unknown with no data', async () => {
    await startDash();
    send({ screenOverride: 'shutdown', can: { shutdown: null } });
    expect(document.querySelectorAll('.status-unknown')).toHaveLength(16);
  });
});

describe('telemetry light', () => {
  const light = () => (screen.getByText('5G').previousElementSibling as HTMLElement).style.backgroundColor;
  const GREEN = 'rgb(0, 255, 102)';
  const RED = 'rgb(255, 51, 51)';
  const none = { lapDelta: null, energyDelta: null, lapsRemaining: null };

  test('is red until trackside data arrives', async () => {
    await startDash();
    expect(light()).toBe(RED);
    send({ mqtt: none });
    expect(light()).toBe(RED);
  });

  test.each(['lapDelta', 'energyDelta', 'lapsRemaining'])('is green with only %s', async (field) => {
    await startDash();
    send({ mqtt: { ...none, [field]: 0 } });
    expect(light()).toBe(GREEN);
  });

  test('fills one bar for each step of signal', async () => {
    await startDash();
    send({ can: { signalStrength: 3 } });
    const bars = Array.from(screen.getByText('5G').nextElementSibling!.children) as HTMLElement[];
    expect(bars.map((b) => b.style.backgroundColor === 'var(--fg-primary)')).toEqual([true, true, true, false]);
  });
});

describe('settings', () => {
  const press = (key: string) => fireEvent.keyDown(window, { key });
  const value = (label: string) => screen.getByText(label).parentElement!.querySelector('.setting-card-value')!.textContent;

  test('the arrow keys choose a driver and a theme, and a restart keeps them', async () => {
    const page = await startDash();
    send({ screenOverride: 'settings' });
    const first = value('Active Driver');
    press('ArrowRight');
    const second = value('Active Driver');
    expect(second).not.toBe(first);
    press('ArrowLeft');
    expect(value('Active Driver')).toBe(first);
    press('ArrowLeft'); // past the start of the list
    const last = value('Active Driver');
    expect(last).not.toBe(first);

    press('ArrowDown');
    expect(value('Theme')).toBe('auto');
    press('ArrowRight');
    expect(value('Theme')).toBe('dark');
    expect(document.body).not.toHaveClass('theme-light');
    press('ArrowRight');
    expect(value('Theme')).toBe('light');
    expect(document.body).toHaveClass('theme-light');
    expect(value('Active Driver')).toBe(last);

    page.unmount();
    await startDash();
    send({ screenOverride: 'settings' });
    expect(value('Active Driver')).toBe(last);
    expect(value('Theme')).toBe('light');
  });

  test('settings that this version does not know go back to the default', async () => {
    localStorage.setItem('dashd.settings', JSON.stringify({ activeDriver: 'Nobody', theme: 'pink' }));
    await startDash();
    send({ screenOverride: 'settings' });
    expect(value('Active Driver')).not.toBe('Nobody');
    expect(value('Theme')).toBe('auto');
  });
});

test('the automatic theme changes at sunset while the dash runs', async () => {
  await startDash({ now: '2026-06-21T20:50:00-05:00' }); // sunset is 20:36 CDT
  expect(document.body).toHaveClass('theme-light');
  wait(180);
  expect(document.body).not.toHaveClass('theme-light');
});

test('D turns the demo data on and off', async () => {
  await startDash();
  send({ can: { eventMode: 1, soc: 11 } });
  fireEvent.keyDown(window, { key: 'd' });
  wait(0.5);
  expect(document.body.textContent).not.toContain('11%');
  fireEvent.keyDown(window, { key: 'D' });
  expect(document.body.textContent).toContain('11%');
});
