// Checks, before `npm run dev` starts Next.js, that the Artemis query gateway
// answers with the token in the repo-root .env. Without this check, the first
// sign of a missing gateway is an error deep in Trackside. The check only
// warns. The viewer still starts, because Orion work does not need a gateway.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import dotenv from 'dotenv';

export const ROOT_ENV = fileURLToPath(new URL('../../../../../../.env', import.meta.url));
const DEFAULT_GATEWAY_URL = 'http://127.0.0.1:8090';
const START = 'From the repo root, run `bash apps/telemetry/stack/server_devtool.sh build`.';
const SETUP = 'See "Run Artemis on your computer" in apps/telemetry/analysis/database/viewer_tool/README.md.';
const ORION = 'To use Orion only, set NEXT_PUBLIC_DEFAULT_LIVE_CAR=orion in the repo-root .env.';

// Values in the process environment win over the file, as in next.config.ts.
export function readEnv(path = ROOT_ENV, environment = process.env) {
  let file = {};
  try { file = dotenv.parse(readFileSync(path)); } catch { /* A missing .env is reported below. */ }
  return { ...file, ...environment };
}

// Fixed text for each problem. The text names QUERY_GATEWAY_URL but never
// prints a value from .env, so no secret can reach the terminal.
export const PROBLEMS = {
  missingToken: `QUERY_API_TOKEN is not set in the repo-root .env. ${START} It creates .env, adds missing keys and starts the gateway. If .env has QUERY_API_TOKEN= with no value, set any value, then run \`bash apps/telemetry/stack/server_devtool.sh up\`. ${ORION} ${SETUP}`,
  unreachable: `The query gateway at QUERY_GATEWAY_URL (default ${DEFAULT_GATEWAY_URL}) does not answer. ${START} ${ORION} ${SETUP}`,
  refusedToken: `The query gateway refused QUERY_API_TOKEN. Make the viewer and the gateway read the same repo-root .env, then run \`bash apps/telemetry/stack/server_devtool.sh up\`. ${SETUP}`,
  gatewayError: `The query gateway answered with an error. Run \`bash apps/telemetry/stack/server_devtool.sh logs ingest\`. ${SETUP}`,
};

// Returns null when Artemis is ready, or else a key of PROBLEMS.
export async function gatewayProblem(env, { fetchImpl = fetch, timeoutMs = 1500 } = {}) {
  const car = (env.NEXT_PUBLIC_DEFAULT_LIVE_CAR || 'artemis').trim().toLowerCase();
  if (car === 'orion') return null;
  if (!env.QUERY_API_TOKEN) return 'missingToken';
  const url = (env.QUERY_GATEWAY_URL || DEFAULT_GATEWAY_URL).replace(/\/$/, '');
  let response;
  try {
    // /v1/signals needs the token and reads no database, so it checks both.
    response = await fetchImpl(`${url}/v1/signals`, {
      headers: { Authorization: `Bearer ${env.QUERY_API_TOKEN}` },
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch {
    return 'unreachable';
  }
  await response.body?.cancel();
  if (response.status === 401) return 'refusedToken';
  return response.ok ? null : 'gatewayError';
}
