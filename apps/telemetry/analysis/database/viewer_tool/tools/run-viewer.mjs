import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { outdatedPackage } from './installed-packages.mjs';
import { createVideoHelper, HELPER_PORT } from './video-helper.mjs';
import { gatewayProblem, PROBLEMS, readEnv } from './gateway-preflight.mjs';

const require = createRequire(import.meta.url);
const mode = process.argv[2] === 'start' ? 'start' : 'dev';
// Warn early in development. A deployed viewer reports gateway errors per request.
if (mode === 'dev') {
  const outdated = outdatedPackage();
  if (outdated) console.warn(`\nYour packages do not match package-lock.json (first difference: ${outdated}). Stop the viewer, run \`npm ci\` in this folder, then start it again.\n`);
  const problem = await gatewayProblem(readEnv());
  if (problem) console.warn(`\nArtemis is not ready: ${PROBLEMS[problem]}\n`);
}
const helper = createVideoHelper();
helper.server.on('error', error => console.log(error.code === 'EADDRINUSE' ? 'Using the existing local video helper.' : `Video helper: ${error.message}`));
helper.server.listen(HELPER_PORT, '127.0.0.1');
const next = spawn(process.execPath, [require.resolve('next/dist/bin/next'), mode, ...(mode === 'dev' ? ['--turbopack'] : []), ...(mode === 'dev' ? ['--port', '3001'] : []), ...process.argv.slice(3)], { stdio: 'inherit', windowsHide: true });
let stopping = false;
const stop = async code => {
  if (stopping) return; stopping = true;
  next.kill(); await helper.close(); process.exit(code);
};
next.on('exit', code => { void stop(code ?? 0); });
next.on('error', () => { void stop(1); });
for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => { void stop(0); });
