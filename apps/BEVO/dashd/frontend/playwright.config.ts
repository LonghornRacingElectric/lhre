import { defineConfig } from '@playwright/test';

const url = 'http://127.0.0.1:4173/dash/';

export default defineConfig({
  testMatch: 'drive.smoke.ts', // Keep browser tests out of Vitest discovery.
  // CI runs a failed test one more time and reports the flake (docs/testing.md#flaky-tests).
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['github']] : 'list',
  use: { baseURL: url, viewport: { width: 800, height: 480 } },
  webServer: {
    command: 'vite preview --host 127.0.0.1 --port 4173 --strictPort --base /dash/',
    url,
  },
});
