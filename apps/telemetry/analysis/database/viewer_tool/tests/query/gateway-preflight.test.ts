import { mkdtempSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, expect, it } from "vitest";
import { gatewayProblem, PROBLEMS, readEnv } from "../../tools/gateway-preflight.mjs";

let server: Server | undefined;
afterEach(async () => {
  if (server) await new Promise<void>(resolve => server!.close(() => resolve()));
  server = undefined;
});

async function gateway(acceptedToken: string, status = 200): Promise<string> {
  server = createServer((req, res) => {
    const ok = req.headers.authorization === `Bearer ${acceptedToken}`;
    res.writeHead(ok ? status : 401, { "content-type": "application/json" });
    res.end("{}");
  });
  await new Promise<void>(resolve => server!.listen(0, "127.0.0.1", resolve));
  return `http://127.0.0.1:${(server!.address() as AddressInfo).port}`;
}

async function closedPort(): Promise<string> {
  const probe = createServer();
  await new Promise<void>(resolve => probe.listen(0, "127.0.0.1", resolve));
  const { port } = probe.address() as AddressInfo;
  await new Promise<void>(resolve => probe.close(() => resolve()));
  return `http://127.0.0.1:${port}`;
}

it("skips the check when the default car is Orion", async () => {
  expect(await gatewayProblem({ NEXT_PUBLIC_DEFAULT_LIVE_CAR: " Orion " })).toBeNull();
});

it("treats an unset default car as Artemis and asks for the token", async () => {
  expect(await gatewayProblem({})).toBe("missingToken");
  expect(PROBLEMS.missingToken).toContain("server_devtool.sh build");
  expect(PROBLEMS.missingToken).toContain("NEXT_PUBLIC_DEFAULT_LIVE_CAR=orion");
});

it("reports a gateway that does not answer", async () => {
  const url = await closedPort();
  expect(await gatewayProblem({ QUERY_API_TOKEN: "t", QUERY_GATEWAY_URL: url })).toBe("unreachable");
});

it("finds a token that the gateway refuses", async () => {
  const url = await gateway("gateway-token");
  expect(await gatewayProblem({ QUERY_API_TOKEN: "made-up", QUERY_GATEWAY_URL: `${url}/` })).toBe("refusedToken");
});

it("reports another gateway error with the logs command", async () => {
  const url = await gateway("t", 500);
  expect(await gatewayProblem({ QUERY_API_TOKEN: "t", QUERY_GATEWAY_URL: url })).toBe("gatewayError");
  expect(PROBLEMS.gatewayError).toContain("logs ingest");
});

it("passes when the gateway accepts the token", async () => {
  const url = await gateway("t");
  expect(await gatewayProblem({ QUERY_API_TOKEN: "t", QUERY_GATEWAY_URL: url })).toBeNull();
});

it("reads the root .env and lets the process environment win", () => {
  const dir = mkdtempSync(join(tmpdir(), "preflight-"));
  const file = join(dir, ".env");
  writeFileSync(file, "QUERY_API_TOKEN=from-file\nQUERY_GATEWAY_URL=http://file\n");
  expect(readEnv(file, { QUERY_GATEWAY_URL: "http://process" })).toMatchObject({ QUERY_API_TOKEN: "from-file", QUERY_GATEWAY_URL: "http://process" });
  expect(readEnv(join(dir, "missing.env"), {})).toEqual({});
});

it("never puts a .env value in the printed text", () => {
  for (const text of Object.values(PROBLEMS) as string[]) expect(text).not.toMatch(/Bearer|local_query_token/);
});
