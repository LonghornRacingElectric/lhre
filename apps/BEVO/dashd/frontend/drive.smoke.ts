import { expect, test, type WebSocketRoute } from '@playwright/test';

// Synthetic dashd frames. Keep the wire format independent of the demo generator.
function frame(seq: number, prndl: 'P' | 'D', speed: number | null, power: number) {
  return JSON.stringify({
    seq,
    can: {
      prndl, speed, power, soc: 78, temperature: 36, odometer: null,
      signalStrength: null, shutdown: null, posContactor: null,
      negContactor: null, prechargeContactor: null,
    },
    mqtt: { lapDelta: -0.42, energyDelta: null, lapsRemaining: 8 },
    pacing: {
      lapEnergyWh: 40, budgetDeltaWh: null, lapElapsedS: 12, lapNumber: 2,
      lastLapNumber: null, lastLapTimeS: null, lastLapEnergyWh: null,
    },
  });
}

test('production dash follows gear, updates driving values and reconnects', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('response', response => {
    if (response.status() >= 400) errors.push(response.status() + ' ' + response.url());
  });
  let navigations = 0;
  page.on('framenavigated', frame => {
    if (frame === page.mainFrame()) navigations++;
  });
  const sockets: WebSocketRoute[] = [];
  await page.routeWebSocket('ws://localhost:8001/', socket => { sockets.push(socket); });
  await page.goto('./');
  const mph = page.getByText('MPH', { exact: true });
  const speed = mph.locator('..').locator('.value-display');
  const pit = page.locator('.pit-container');
  await expect(mph).toBeInViewport();
  await expect.poll(() => sockets.length).toBe(1);
  const live = sockets[0];
  live.send(frame(1, 'P', 0, 0));
  await expect(pit).toBeVisible();
  live.send(frame(2, 'D', 42.7, 31));
  await expect(speed).toHaveText('43');
  await expect(speed).toBeInViewport();
  const values = page.locator('.value-display');
  for (const text of ['31kW', '78%', '36\u00b0C', '-0.42 s']) {
    await expect(values.filter({ hasText: text })).toBeVisible();
  }

  live.send(frame(3, 'D', 27, -9));
  await expect(speed).toHaveText('27');
  await expect(values.filter({ hasText: '-9kW' })).toBeVisible();
  live.send(frame(4, 'D', null, 0));
  await expect(speed).toHaveText('--');

  await live.close();
  await expect.poll(() => sockets.length).toBe(2);
  sockets[1].send(frame(5, 'D', 54, 22));
  await expect(speed).toHaveText('54');
  await expect(values.filter({ hasText: '22kW' })).toBeVisible();

  for (const screen of [pit, page.locator('.shutdown-container'), page.locator('.settings-screen'), mph]) {
    await page.keyboard.press('Enter');
    await expect(screen).toBeVisible();
  }
  await expect(speed).toHaveText('54');
  expect(navigations).toBe(1);
  expect(errors).toEqual([]);
});
