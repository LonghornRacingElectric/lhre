// @vitest-environment node
import { mkdtempSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { build } from 'vite';

// BeamNG opens index.html from its mod folder. Vite's default tags give a blank page when Chromium opens a file directly.
test('the built page loads classic, relative files, so it also runs without a web server', async () => {
  const outDir = mkdtempSync(join(tmpdir(), 'dash-build-'));
  try {
    await build({ root: __dirname, logLevel: 'error', build: { outDir, emptyOutDir: true } });
    const html = readFileSync(join(outDir, 'index.html'), 'utf8');
    expect(html).toMatch(/<script defer src="\.\/assets\/[^"]+\.js">/);
    expect(html).toMatch(/<link rel="stylesheet" href="\.\/assets\/[^"]+\.css">/);
    expect(html).not.toMatch(/type="module"|crossorigin|(src|href)="\//);

    const css = readdirSync(join(outDir, 'assets')).find((f) => f.endsWith('.css'))!;
    expect(readFileSync(join(outDir, 'assets', css), 'utf8')).not.toMatch(/[{;]inset:/);
  } finally {
    rmSync(outDir, { recursive: true, force: true });
  }
}, 60_000);
