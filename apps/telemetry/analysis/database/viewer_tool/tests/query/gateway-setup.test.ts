import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { gatewayJSON } from "../../src/lib/query/client";
import { gatewayRequest } from "../../src/lib/query/gateway";

// The route lets a request with the right bearer token through without a
// viewer session, so these tests need no sign-in mock.
vi.mock("next-auth/jwt", () => ({ getToken: vi.fn(async () => null) }));

const TOKEN = "viewer-token";
let server: Server | undefined;

// A fake gateway that accepts one token, like the real one.
async function startGateway(acceptedToken: string): Promise<string> {
  server = createServer((req, res) => {
    if (req.headers.authorization !== `Bearer ${acceptedToken}`) {
      res.writeHead(401, { "content-type": "application/json" });
      res.end(JSON.stringify({ error: { code: "unauthorized", message: "A gateway bearer token is required" } }));
      return;
    }
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ sessions: [] }));
  });
  await new Promise<void>(resolve => server!.listen(0, "127.0.0.1", resolve));
  return `http://127.0.0.1:${(server!.address() as AddressInfo).port}`;
}

// A loopback port with nothing on it: bind one, then close it.
async function closedPortUrl(): Promise<string> {
  const probe = createServer();
  await new Promise<void>(resolve => probe.listen(0, "127.0.0.1", resolve));
  const { port } = probe.address() as AddressInfo;
  await new Promise<void>(resolve => probe.close(() => resolve()));
  return `http://127.0.0.1:${port}`;
}

function viewerRequest(): NextRequest {
  return new NextRequest("http://localhost:3001/api/query/sessions", { headers: { authorization: `Bearer ${TOKEN}` } });
}

beforeEach(() => {
  vi.stubEnv("QUERY_API_TOKEN", TOKEN);
});
afterEach(async () => {
  vi.unstubAllEnvs();
  if (server) await new Promise<void>(resolve => server!.close(() => resolve()));
  server = undefined;
});

it("tells the developer how to start the gateway when the token is missing", async () => {
  vi.stubEnv("QUERY_API_TOKEN", "");
  const response = await gatewayRequest(viewerRequest(), "/v1/sessions");
  expect(response.status).toBe(503);
  const { error } = await response.json();
  expect(error.code).toBe("gateway_unavailable");
  expect(error.message).toContain("QUERY_API_TOKEN is not configured");
  expect(error.message).toContain("server_devtool.sh build");
  expect(error.message).toContain("NEXT_PUBLIC_DEFAULT_LIVE_CAR=orion");
  await expect(gatewayJSON("/v1/sessions")).rejects.toThrow(/server_devtool\.sh build/);
});

it("names the gateway URL when nothing listens there", async () => {
  const url = await closedPortUrl();
  vi.stubEnv("QUERY_GATEWAY_URL", url);
  const response = await gatewayRequest(viewerRequest(), "/v1/sessions");
  expect(response.status).toBe(503);
  const { error } = await response.json();
  expect(error.code).toBe("gateway_unavailable");
  expect(error.message).toContain(`${url} does not answer`);
  await expect(gatewayJSON("/v1/sessions")).rejects.toThrow(`${url} does not answer`);
});

it("reports a token mismatch instead of passing the gateway 401 to the browser", async () => {
  vi.stubEnv("QUERY_GATEWAY_URL", await startGateway("gateway-token"));
  const response = await gatewayRequest(viewerRequest(), "/v1/sessions");
  // 401 would tell the browser to sign in again, which does not help.
  expect(response.status).toBe(502);
  const { error } = await response.json();
  expect(error.code).toBe("gateway_token_mismatch");
  expect(error.message).toContain("same value from the repo-root .env");
  await expect(gatewayJSON("/v1/sessions")).rejects.toThrow(/refused the viewer's QUERY_API_TOKEN/);
});

it("passes a good response through unchanged", async () => {
  vi.stubEnv("QUERY_GATEWAY_URL", await startGateway(TOKEN));
  const response = await gatewayRequest(viewerRequest(), "/v1/sessions");
  expect(response.status).toBe(200);
  expect(await response.json()).toEqual({ sessions: [] });
  await expect(gatewayJSON("/v1/sessions")).resolves.toEqual({ sessions: [] });
});
