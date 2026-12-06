import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { gatewayJSON } from "../../src/lib/query/client";
import { gatewayRequest } from "../../src/lib/query/gateway";

// The route lets a request with the right bearer token through without a
// viewer session, so these tests need no sign-in mock.
vi.mock("next-auth/jwt", () => ({ getToken: vi.fn(async () => null) }));

const TOKEN = "viewer-token";
const URL = "http://gateway.test";
const fetchMock = vi.fn<typeof fetch>();

// A fake gateway at the fetch boundary that accepts one token, like the real one.
function gatewayAccepts(acceptedToken: string) {
  fetchMock.mockImplementation(async (_input, init) => {
    const auth = new Headers(init?.headers).get("authorization");
    if (auth !== `Bearer ${acceptedToken}`) {
      return Response.json({ error: { code: "unauthorized", message: "A gateway bearer token is required" } }, { status: 401 });
    }
    return Response.json({ sessions: [] });
  });
}

function viewerRequest(): NextRequest {
  return new NextRequest("http://localhost:3001/api/query/sessions", { headers: { authorization: `Bearer ${TOKEN}` } });
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  vi.stubEnv("QUERY_API_TOKEN", TOKEN);
  vi.stubEnv("QUERY_GATEWAY_URL", URL);
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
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
  expect(fetchMock).not.toHaveBeenCalled();
});

it("names the gateway URL when nothing answers there", async () => {
  const refused = new TypeError("fetch failed", { cause: Object.assign(new Error("connect ECONNREFUSED"), { code: "ECONNREFUSED" }) });
  fetchMock.mockRejectedValue(refused);
  const response = await gatewayRequest(viewerRequest(), "/v1/sessions");
  expect(response.status).toBe(503);
  const { error } = await response.json();
  expect(error.code).toBe("gateway_unavailable");
  expect(error.message).toContain(`${URL} does not answer`);
  const thrown = await gatewayJSON("/v1/sessions").catch(e => e);
  expect(thrown.message).toContain(`${URL} does not answer`);
  expect(thrown.cause).toBe(refused);
});

it("keeps a timeout as a timeout, not as a missing gateway", async () => {
  const timeout = new DOMException("The operation was aborted due to timeout", "TimeoutError");
  fetchMock.mockRejectedValue(timeout);
  await expect(gatewayJSON("/v1/sessions")).rejects.toBe(timeout);
});

it("reports a token mismatch instead of passing the gateway 401 to the browser", async () => {
  gatewayAccepts("gateway-token");
  const response = await gatewayRequest(viewerRequest(), "/v1/sessions");
  // 401 would tell the browser to sign in again, which does not help.
  expect(response.status).toBe(502);
  const { error } = await response.json();
  expect(error.code).toBe("gateway_token_mismatch");
  expect(error.message).toContain("same value from the repo-root .env");
  await expect(gatewayJSON("/v1/sessions")).rejects.toThrow(/refused the viewer's QUERY_API_TOKEN/);
});

it("passes a good response through unchanged", async () => {
  gatewayAccepts(TOKEN);
  const response = await gatewayRequest(viewerRequest(), "/v1/sessions");
  expect(response.status).toBe(200);
  expect(await response.json()).toEqual({ sessions: [] });
  expect(String(fetchMock.mock.calls[0][0])).toBe(`${URL}/v1/sessions`);
  await expect(gatewayJSON("/v1/sessions")).resolves.toEqual({ sessions: [] });
});
