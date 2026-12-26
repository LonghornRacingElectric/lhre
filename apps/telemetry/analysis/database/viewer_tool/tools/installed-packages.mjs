// Finds packages that differ from package-lock.json, before `npm run dev`
// starts Next.js. After a pull that changes the lock file, the viewer still
// starts with the old packages and gives no sign of it.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const VIEWER = fileURLToPath(new URL('..', import.meta.url));

// npm writes node_modules/.package-lock.json on each install. It lists what is
// on disk. Returns the first package that differs, or null.
export function outdatedPackage(dir = VIEWER) {
  const packages = path => JSON.parse(readFileSync(join(dir, path), 'utf8')).packages;
  const wanted = packages('package-lock.json');
  let installed;
  try { installed = packages('node_modules/.package-lock.json'); } catch { return 'node_modules'; }
  for (const [path, { version, optional, devOptional }] of Object.entries(wanted)) {
    if (path === '') continue; // The viewer itself.
    // npm leaves out optional packages for other systems.
    if (!installed[path] && (optional || devOptional)) continue;
    if (installed[path]?.version !== version) return path.replace(/^.*node_modules\//, '');
  }
  return null;
}
