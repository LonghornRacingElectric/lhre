// Error text for the three ways a local viewer fails to reach the Artemis
// query gateway. Each message names the next step, so that a developer does
// not guess a token or start the wrong service.
export const DEFAULT_GATEWAY_URL = "http://127.0.0.1:8090";
const SETUP = "See \"Run Artemis on your computer\" in apps/telemetry/analysis/database/viewer_tool/README.md.";
const START = "From the repo root, run `bash apps/telemetry/stack/server_devtool.sh build`, then restart the viewer.";

export function gatewayUrl(): string {
  return process.env.QUERY_GATEWAY_URL || DEFAULT_GATEWAY_URL;
}

export function missingTokenMessage(): string {
  return `QUERY_API_TOKEN is not configured. Artemis reads go through the query gateway. ${START} If .env has QUERY_API_TOKEN= with no value, set any value first. ${SETUP} To use Orion only, set NEXT_PUBLIC_DEFAULT_LIVE_CAR=orion.`;
}

export function unreachableMessage(url = gatewayUrl()): string {
  return `The query gateway at ${url} does not answer. ${START} ${SETUP}`;
}

export function rejectedTokenMessage(): string {
  return `The query gateway refused the viewer's QUERY_API_TOKEN. The viewer and the gateway must read the same value from the repo-root .env. After you change it, run \`bash apps/telemetry/stack/server_devtool.sh up\` and restart the viewer. ${SETUP}`;
}
