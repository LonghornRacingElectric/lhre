import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, it, vi } from "vitest";
import { gatewayProblem, PROBLEMS, readEnv } from "../../tools/gateway-preflight.mjs";

// A fake gateway at the fetch boundary that accepts one token.
function gateway(acceptedToken: string, status = 200) {
  return vi.fn(async (_url: string, init: RequestInit) => {
    const ok = new Headers(init.headers).get("authorization") === `Bearer ${acceptedToken}`;
    return new Response("{}", { status: ok ? status : 401 });
  });
}

it("skips the check when the default car is Orion", async () => {
  const fetchImpl = gateway("t");
  expect(await gatewayProblem({ NEXT_PUBLIC_DEFAULT_LIVE_CAR: " Orion " }, { fetchImpl })).toBeNull();
  expect(fetchImpl).not.toHaveBeenCalled();
});

it("treats an unset default car as Artemis and asks for the token", async () => {
  expect(await gatewayProblem({})).toBe("missingToken");
  expect(await gatewayProblem({ QUERY_API_TOKEN: "" })).toBe("missingToken");
  expect(PROBLEMS.missingToken).toContain("server_devtool.sh build");
  // build keeps an existing empty value, so the text must say to fill it.
  expect(PROBLEMS.missingToken).toContain("QUERY_API_TOKEN= with no value");
  expect(PROBLEMS.missingToken).toContain("NEXT_PUBLIC_DEFAULT_LIVE_CAR=orion");
});

it("reports a gateway that does not answer", async () => {
  const fetchImpl = vi.fn(async () => { throw new TypeError("fetch failed"); });
  expect(await gatewayProblem({ QUERY_API_TOKEN: "t", QUERY_GATEWAY_URL: "http://gateway.test" }, { fetchImpl })).toBe("unreachable");
});

it("finds a token that the gateway refuses, and trims a trailing slash", async () => {
  const fetchImpl = gateway("gateway-token");
  expect(await gatewayProblem({ QUERY_API_TOKEN: "made-up", QUERY_GATEWAY_URL: "http://gateway.test/" }, { fetchImpl })).toBe("refusedToken");
  expect(fetchImpl.mock.calls[0][0]).toBe("http://gateway.test/v1/signals");
});

it("reports another gateway error with the logs command", async () => {
  expect(await gatewayProblem({ QUERY_API_TOKEN: "t" }, { fetchImpl: gateway("t", 500) })).toBe("gatewayError");
  expect(PROBLEMS.gatewayError).toContain("logs ingest");
});

it("passes when the gateway accepts the token, at the default URL", async () => {
  const fetchImpl = gateway("t");
  expect(await gatewayProblem({ QUERY_API_TOKEN: "t" }, { fetchImpl })).toBeNull();
  expect(fetchImpl.mock.calls[0][0]).toBe("http://127.0.0.1:8090/v1/signals");
});

it("never puts a .env value in the printed text", () => {
  for (const text of Object.values(PROBLEMS) as string[]) expect(text).not.toMatch(/Bearer|local_query_token/);
});

it("reads the root .env and lets the process environment win", () => {
  const dir = mkdtempSync(join(tmpdir(), "preflight-"));
  const file = join(dir, ".env");
  writeFileSync(file, "QUERY_API_TOKEN=from-file\nQUERY_GATEWAY_URL=http://file\n");
  expect(readEnv(file, { QUERY_GATEWAY_URL: "http://process" })).toMatchObject({ QUERY_API_TOKEN: "from-file", QUERY_GATEWAY_URL: "http://process" });
  expect(readEnv(join(dir, "missing.env"), {})).toEqual({});
});
