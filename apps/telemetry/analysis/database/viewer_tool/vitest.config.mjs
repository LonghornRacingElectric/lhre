// vitest: tests/driveday (drive day viewer), tests/trackside (lap time parser, session names) and tests/motec (export file names). Run: npm run test:driveday
import { fileURLToPath } from "node:url";

export default {
  // "@/" is the app's import root (tsconfig paths), so tests can load modules that use it, such as the API route.
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  // Components under test use JSX without importing React, as the app build does.
  esbuild: { jsx: "automatic" },
  test: { environment: "node", include: ["tests/**/*.test.ts"] },
};
