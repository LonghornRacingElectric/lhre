// vitest: every suite in tests/. Run: npm run test:driveday
import { fileURLToPath } from "node:url";

export default {
  // "@/" is the app's import root (tsconfig paths), so tests can load modules that use it, such as the API route.
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  // Components under test use JSX without importing React, as the app build does.
  esbuild: { jsx: "automatic" },
  // CI runs a failed test one more time and reports the flake (docs/testing.md#flaky-tests).
  test: { environment: "node", include: ["tests/**/*.test.ts"], retry: process.env.CI ? 1 : 0 },
};
