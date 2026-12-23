import { readdirSync } from "node:fs";
import { join } from "node:path";
import { NextRequest } from "next/server";
import { unstable_doesMiddlewareMatch as middlewareMatches } from "next/experimental/testing/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { accessUser } from "../../src/lib/access";
import * as middlewareModule from "../../src/middleware";
import { POST as presence } from "../../src/app/api/motec/live/presence/route";

/* Who the viewer lets in. stack/oauth2_proxy/oauth2_proxy_test.py shows that the real proxy sends these headers. */

const middleware = middlewareModule.default;
const config = (middlewareModule as { config?: object }).config ?? {};
const SECRET = "proxy-secret";
const ORG = "LonghornRacingElectric";
const basic = (text: string) => ({ authorization: `Basic ${btoa(text)}` });
const member = new Headers({ ...basic(`driver:${SECRET}`), "x-forwarded-groups": `${ORG},${ORG}:electronics` });
const admin = new Headers({ ...basic(`lead:${SECRET}`), "x-forwarded-groups": `${ORG},${ORG}:telemetry` });
const request = (path: string, headers?: HeadersInit, method = "GET") => new NextRequest(`https://viewer.test${path}`, { method, headers });
const passes = (response: Response) => response.headers.get("x-middleware-next") === "1";

beforeEach(() => vi.stubEnv("SIGN_IN_PROXY_SECRET", SECRET));
afterEach(() => vi.unstubAllEnvs());

describe("accessUser", () => {
  it("names the person from the proxy's header", () => {
    expect(accessUser(member)).toEqual({ name: "driver", isAdmin: false });
    expect(accessUser(new Headers(basic(`driver:${SECRET}`)))).toEqual({ name: "driver", isAdmin: false });
  });

  it("makes an admin only of a member of the telemetry team", () => {
    expect(accessUser(admin)).toEqual({ name: "lead", isAdmin: true });
    for (const groups of ["", "telemetry", "Other:telemetry", `${ORG}:telemetry-guests`, `${ORG}:telemetry:x`]) {
      expect(accessUser(new Headers({ ...basic(`driver:${SECRET}`), "x-forwarded-groups": groups })), groups).toMatchObject({ isAdmin: false });
    }
  });

  it.each([
    ["no header", {}],
    ["another secret of the same length", basic("driver:proxy-secreT")],
    ["the start of the secret", basic("driver:proxy")],
    ["more than the secret", basic(`driver:${SECRET}x`)],
    ["an empty secret", basic("driver:")],
    ["no name", basic(`:${SECRET}`)],
    ["no colon", basic(SECRET)],
    ["the secret as a bearer token", { authorization: `Bearer ${SECRET}` }],
    ["text that is not base64", { authorization: "Basic %%%" }],
    ["only the team header", { "x-forwarded-groups": `${ORG}:telemetry`, "x-forwarded-user": "lead" }],
  ])("refuses a request with %s", (_name, headers) => {
    expect(accessUser(new Headers(headers as HeadersInit))).toBeNull();
  });

  it("refuses everyone when a deployed viewer has no secret", () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("SIGN_IN_PROXY_SECRET", "");
    for (const headers of [admin, new Headers(), new Headers(basic("lead:"))]) expect(accessUser(headers)).toBeNull();
  });

  it("signs in a local admin only in development with no secret", () => {
    vi.stubEnv("NODE_ENV", "development");
    expect(accessUser(new Headers())).toBeNull();
    vi.stubEnv("SIGN_IN_PROXY_SECRET", "");
    expect(accessUser(new Headers())).toEqual({ name: "local", isAdmin: true });
  });
});

describe("middleware", () => {
  const api = join(__dirname, "../../src/app/api");
  const routes = readdirSync(api, { recursive: true, encoding: "utf8" })
    .filter((file) => file.endsWith("route.ts"))
    .map((file) => "/api/" + file.replace(/\/route\.ts$/, "").replace(/\[[^\]]+\]/g, "x"));

  it("closes every API route, page and file to a request from outside the proxy", () => {
    expect(routes.length).toBeGreaterThan(40);
    for (const path of [...routes, "/", "/trackside-live", "/telem_logo.png", "/api/logsync/x.png",
      // A .png name must not open an API route. The day route reads only the date part of the name.
      "/api/motec/day/2026-12-01-extra.png", "/_next/image", "/_next/static/x.js"]) {
      expect(middlewareMatches({ config, nextConfig: {}, url: path }), path).toBe(true);
      for (const method of ["GET", "POST", "PUT", "DELETE"]) {
        expect(middleware(request(path, undefined, method)).status, `${method} ${path}`).toBe(401);
      }
    }
  });

  it("lets a signed-in person through", () => {
    expect(passes(middleware(request("/api/dash/messages", member, "PUT")))).toBe(true);
  });

  it("passes a script's bearer token to the query routes and nowhere else", () => {
    const headers = { authorization: "Bearer anything" };
    for (const path of ["/api/query", "/api/query/sessions"]) expect(passes(middleware(request(path, headers, "POST"))), path).toBe(true);
    for (const path of ["/api/queryx", "/api/dash/messages", "/api/query/../dash/messages"]) {
      expect(middleware(request(path, headers, "POST")).status, path).toBe(401);
    }
  });
});

it("lets only an admin force leadership of a live session", async () => {
  const post = async (clientId: string, action: string | undefined, headers: Headers) =>
    (await presence(new NextRequest("https://viewer.test/api/motec/live/presence", {
      method: "POST", headers, body: JSON.stringify({ clientId, action }),
    }))).json();
  await post("first", undefined, member);
  expect(await post("second", "force", member)).toMatchObject({ role: "mirror", leader: "first" });
  expect(await post("second", "force", admin)).toMatchObject({ role: "leader", leader: "second" });
});
