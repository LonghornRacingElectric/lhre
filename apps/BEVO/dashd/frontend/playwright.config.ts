import { defineConfig } from '@playwright/test';

const url = 'http://127.0.0.1:4173/dash/';

export default defineConfig({
  testMatch: 'drive.smoke.ts', // Keep browser tests out of Vitest discovery.
  use: { baseURL: url, viewport: { width: 800, height: 480 } },
  webServer: {
    command: 'vite preview --host 127.0.0.1 --port 4173 --strictPort --base /dash/',
    url,
  },
});
