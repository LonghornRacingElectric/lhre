// What the driver sees on the driving screen for the frames that dashd sends.
import { screen } from '@testing-library/react';
import { reading, readingStyle, send, startDash } from './testDash';

const GREEN = 'rgb(0, 255, 102)';
const RED = 'rgb(255, 51, 51)';
const bar = (name: string) => screen.getByTestId(name).style;
/** The energy delta is in three elements, so that the point stays in the center. */
const energyDelta = () => {
  const panel = screen.getByText('Energy Delta').parentElement!;
  const [point, whole, tenths] = Array.from(panel.lastElementChild!.children) as HTMLElement[];
  return { text: `${whole.textContent}${point.textContent}${tenths.textContent}`, color: whole.style.color };
};

test('shows every value of a car at speed', async () => {
  await startDash();
  send();
  expect(reading('MPH')).toBe('60');
  expect(reading('PWR')).toBe('45kW');
  expect(reading('TEMP')).toBe('44°C');
  expect(reading('SOC')).toBe('78%');
  expect(reading('BB')).toBe('50%');
  expect(reading('SES')).toBe('8');
  expect(reading('LAP DELTA')).toBe('-0.42 s');
  expect(reading('BUDGET')).toBe('225Wh/lap');
  expect(reading('GEAR')).toBe('D');
  expect(reading('HV')).toBe('ON');
  expect(reading('REGEN')).toBe('ON');
  expect(reading('MODE')).toBe('ENDUR');
  expect(energyDelta().text).toBe('-12.0 Wh');
  expect(screen.getByText('30 kW')).toBeInTheDocument();
  expect(screen.getByText('225 Wh/lap')).toBeInTheDocument();
});

test('shows a dash, not a zero, for each value that the car stops sending', async () => {
  await startDash();
  send();
  send({
    can: { speed: null, power: null, temperature: null, soc: null, brakeBias: null, prndl: null,
      posContactor: null, negContactor: null, regenEnabled: null, eventMode: null },
    mqtt: { lapDelta: null, energyDelta: null, lapsRemaining: null, targetPower: null },
    pacing: { budgetDeltaWh: null, lapBudgetWh: null },
  });
  expect(reading('MPH')).toBe('--');
  expect(reading('PWR')).toBe('--kW');
  expect(reading('TEMP')).toBe('--°C');
  expect(reading('SOC')).toBe('--%');
  expect(reading('BB')).toBe('--%');
  expect(reading('SES')).toBe('--');
  expect(reading('LAP DELTA')).toBe('--');
  expect(reading('BUDGET')).toBe('--Wh/lap');
  expect(reading('Energy Delta')).toBe('--');
  for (const pill of ['GEAR', 'HV', 'REGEN', 'MODE']) expect(reading(pill)).toBe('—');
  expect(screen.getByText('-- kW')).toBeInTheDocument();
});

test('shows zero as a number', async () => {
  await startDash();
  send({ can: { speed: 0, power: 0, soc: 0, temperature: 0 }, mqtt: { lapDelta: 0, energyDelta: 0, lapsRemaining: 0 } });
  expect(reading('MPH')).toBe('0');
  expect(reading('PWR')).toBe('0kW');
  expect(reading('SOC')).toBe('0%');
  expect(reading('SES')).toBe('0');
  expect(reading('LAP DELTA')).toBe('0.00 s');
  expect(energyDelta().text).toBe('0.0 Wh');
});

describe('deltas are green when the driver does well', () => {
  test('lap delta: faster is green', async () => {
    await startDash();
    send({ mqtt: { lapDelta: -0.5 } });
    expect(readingStyle('LAP DELTA').color).toBe(GREEN);
    send({ mqtt: { lapDelta: 1.25 } });
    expect(reading('LAP DELTA')).toBe('+1.25 s');
    expect(readingStyle('LAP DELTA').color).toBe(RED);
  });

  // Trackside sends energy used minus the budget.
  test('energy delta: under budget is green', async () => {
    await startDash();
    send({ mqtt: { energyDelta: -12 } });
    expect(energyDelta()).toEqual({ text: '-12.0 Wh', color: GREEN });
    send({ mqtt: { energyDelta: 12.4 } });
    expect(energyDelta()).toEqual({ text: '+12.4 Wh', color: RED });
  });

  test('energy delta rounds over a whole number', async () => {
    await startDash();
    send({ mqtt: { energyDelta: 12.97 } });
    expect(energyDelta().text).toBe('+13.0 Wh');
  });

  test('budget readings: over budget is red', async () => {
    await startDash();
    send({ pacing: { lapEnergyWh: 140.4, budgetDeltaWh: 15 } });
    expect(reading('USED')).toBe('140Wh');
    expect(readingStyle('BUDGET').color).toBe(RED);
    expect(screen.getByText(/^\+15/)).toBeInTheDocument();
    send({ pacing: { budgetDeltaWh: -15 } });
    expect(readingStyle('BUDGET').color).toBe(GREEN);
    expect(screen.getByText(/^-15/)).toBeInTheDocument();
  });
});

describe('bars', () => {
  // The first 20% of the power bar is regen to 20 kW, the rest is drive to 80 kW.
  test.each([
    [0, 20, 0], [40, 20, 40], [80, 20, 80], [120, 20, 80],
    [-10, 10, 10], [-20, 0, 20], [-60, 0, 20],
  ])('power %d kW fills from %d%% for %d%%', async (power, left, width) => {
    await startDash();
    send({ can: { power } });
    expect(parseFloat(bar('power-fill').left)).toBeCloseTo(left);
    expect(parseFloat(bar('power-fill').width)).toBeCloseTo(width);
    expect(bar('power-fill').background).toContain(power < 0 ? 'to right' : 'to left');
  });

  // The middle is on budget, and each end is 150 Wh.
  test.each([
    [0, 50, 0], [75, 50, 25], [150, 50, 50], [400, 50, 50],
    [-75, 25, 25], [-150, 0, 50], [-400, 0, 50],
  ])('energy budget %d Wh fills from %d%% for %d%%', async (budgetDeltaWh, left, width) => {
    await startDash();
    send({ pacing: { budgetDeltaWh } });
    expect(parseFloat(bar('energy-budget-fill').left)).toBeCloseTo(left);
    expect(parseFloat(bar('energy-budget-fill').width)).toBeCloseTo(width);
    expect(bar('energy-budget-fill').background).toContain(budgetDeltaWh < 0 ? 'to right' : 'to left');
  });

  test('the energy budget bar is empty with no power target', async () => {
    await startDash();
    send({ pacing: { budgetDeltaWh: null } });
    expect(screen.queryByTestId('energy-budget-fill')).toBeNull();
  });

  test.each([
    [null, 50, 0], [0.25, 50, 25], [0.9, 50, 50], [-0.25, 25, 25], [-0.9, 0, 50],
  ])('lap delta rate %d s/s fills from %d%% for %d%%', async (lapDeltaRate, left, width) => {
    await startDash();
    send({ mqtt: { lapDeltaRate } });
    expect(parseFloat(bar('rate-fill').left)).toBeCloseTo(left);
    expect(parseFloat(bar('rate-fill').width)).toBeCloseTo(width);
  });

  // The style is a share of the column less its border: calc(0.78 * (100% - 8px)).
  const height = (name: string) => Number(/^calc\(([\d.]+) \*/.exec(bar(name).height)?.[1] ?? 1);
  test('charge and temperature fill their columns', async () => {
    await startDash();
    send({ can: { soc: 78, temperature: 45 } });
    expect(height('soc-fill')).toBeCloseTo(0.78);
    expect(height('temp-fill')).toBeCloseTo(0.75); // full at the 60 °C cell limit
    send({ can: { soc: 130, temperature: 90 } });
    expect(height('soc-fill')).toBe(1);
    expect(height('temp-fill')).toBe(1);
    send({ can: { soc: -5, temperature: -5 } });
    expect(height('soc-fill')).toBe(0);
    expect(height('temp-fill')).toBe(0);
  });
});

test('warns about a hot battery above 55 °C', async () => {
  await startDash();
  send({ can: { temperature: 50 } });
  expect(bar('temp-fill').background).toBe('rgb(191, 87, 0)');
  send({ can: { temperature: 55 } });
  expect(bar('temp-fill').background).toBe('rgb(255, 0, 0)');
  expect(screen.queryByText('High Battery Temp')).toBeNull();
  send({ can: { temperature: 55.1 } });
  expect(screen.getByText('High Battery Temp')).toBeInTheDocument();
});

test('marks a power target that trackside stopped sending', async () => {
  await startDash();
  send({ mqtt: { targetPowerStale: true } });
  expect(screen.getByText('STALE')).toBeInTheDocument();
  expect(screen.getByText('30 kW', { exact: false })).toBeInTheDocument();
  send({ mqtt: { targetPowerStale: false } });
  expect(screen.queryByText('STALE')).toBeNull();
});

test.each([
  [true, true, 'ON'], [false, true, 'WAIT'], [false, false, 'OFF'],
])('high voltage with + contactor %s and - contactor %s reads %s', async (posContactor, negContactor, text) => {
  await startDash();
  send({ can: { posContactor, negContactor } });
  expect(reading('HV')).toBe(text);
});

test.each([
  [0, '—'], [1, 'ACCEL'], [2, 'SKID'], [3, 'AUTOX'], [4, 'ENDUR'], [9, '9'],
])('event mode %d reads %s', async (eventMode, text) => {
  await startDash();
  send({ can: { eventMode } });
  expect(reading('MODE')).toBe(text);
});

test('shows lap times as minutes and seconds', async () => {
  await startDash();
  send({ mqtt: { bestLapTime: 83.1, lastLapTime: 59.4, currentLapTime: null } });
  expect(reading('BEST')).toBe('1:23.10');
  expect(reading('LAST')).toBe('0:59.40');
  expect(reading('CURR')).toBe('--:--.--');
});
