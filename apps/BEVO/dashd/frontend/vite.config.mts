import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

export default defineConfig({
  // Relative asset paths, so one build works from the car's web root and from the BeamNG mod folder.
  base: './',
  plugins: [
    react(),
    {
      // BeamNG loads the page from local://, where a browser can refuse module scripts and
      // crossorigin requests. The bundle is an IIFE, so a classic deferred script can run it.
      name: 'classic-script',
      apply: 'build',
      transformIndexHtml: {
        order: 'post',
        handler: (html) =>
          html.replace('<script type="module" crossorigin', '<script defer').replace('<link rel="stylesheet" crossorigin', '<link rel="stylesheet"'),
      },
    },
  ],
  server: { port: 3000 },
  build: {
    outDir: 'build',
    // The syntax level of the old Create React App bundle. The car's browser may be old.
    target: 'es2019',
    // An ES target alone lets the minifier write newer CSS, such as inset (Chrome 87).
    cssTarget: ['chrome80', 'safari13'],
    // Without this, an IIFE build puts the CSS inside the JS file.
    cssCodeSplit: false,
    modulePreload: false,
    sourcemap: process.env.GENERATE_SOURCEMAP !== 'false',
    rollupOptions: { output: { format: 'iife', inlineDynamicImports: true } },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/setupTests.ts',
    // CI runs a failed test one more time and reports the flake (docs/testing.md#flaky-tests).
    retry: process.env.CI ? 1 : 0,
  },
});
