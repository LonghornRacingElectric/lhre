import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PERMISSIONS, type AccessRule } from "../../src/lib/permissions";

/* The access matrix on the write routes, with Postgres replaced by a fake pool. */

const db = vi.hoisted(() => ({ rules: [] as AccessRule[], down: false, query: vi.fn(), connect: vi.fn() }));
vi.mock("@/lib/db-telemetry", () => ({ default: db }));
const { PUT: putRacePlan } = await import("../../src/app/api/dash/raceplan/route");
const { POST: postLap } = await import("../../src/app/api/laps/route");
const accessRoute = await import("../../src/app/api/admin/access/route");

const SECRET = "proxy-secret";
const as = (name: string, role: string) => ({ authorization: `Basic ${btoa(`${name}:${SECRET}`)}`, "x-telemetry-role": role });
const member = as("driver", "Viewer");
const lead = as("lead", "Admin");
const call = (path: string, method: string, headers: Record<string, string>, body?: object) =>
  new NextRequest(`https://viewer.test${path}`, { method, headers, body: body && JSON.stringify(body) });
const racePlan = (headers: Record<string, string>) => putRacePlan(call("/api/dash/raceplan", "PUT", headers, { totalLaps: 22, budgetKwh: 6 }));
const lap = (headers: Record<string, string>) => postLap(call("/api/laps", "POST", headers, { event_id: 7, time: 5000 }));
const setCell = (headers: Record<string, string>, body: object) => accessRoute.PUT(call("/api/admin/access", "PUT", headers, body));

let cacheDir = "";
beforeEach(() => {
  cacheDir = mkdtempSync(join(tmpdir(), "access-routes-"));
  vi.stubEnv("SIGN_IN_PROXY_SECRET", SECRET);
  vi.stubEnv("CACHE_DIR", cacheDir);
  db.rules = [];
  db.down = false;
  // Like pg, take the text and the values, or one object with both.
  db.query.mockReset().mockImplementation(async (query: string | { text: string; values: unknown[] }, values: unknown[] = []) => {
    const [sql, params] = typeof query === "string" ? [query, values] : [query.text, query.values];
    if (db.down) throw new Error('relation "access_rule" does not exist');
    if (sql.includes("FROM access_rule WHERE")) return { rows: db.rules.filter((r) => (params[0] as string[]).includes(r.subject)) };
    return { rows: [{ subject: params[0], permission: params[1], effect: params[2], changed_by: params[3], changed_at: "now" }] };
  });
  const client = { query: vi.fn(async (sql: string) => ({ rows: sql.includes("FROM event") ? [{ start_time: 1000 }] : [] })), release: vi.fn() };
  db.connect.mockReset().mockResolvedValue(client);
});
afterEach(() => {
  vi.unstubAllEnvs();
  rmSync(cacheDir, { recursive: true, force: true });
});

describe("the default matrix", () => {
  it("refuses a car write from a person outside the telemetry team", async () => {
    const response = await racePlan(member);
    expect(response.status).toBe(403);
    expect((await response.json()).error).toContain("car.send");
    expect(readdirSync(cacheDir)).toEqual([]);
    expect((await racePlan(lead)).status).toBe(200);
  });

  it("lets any org member write a lap", async () => {
    expect((await lap(member)).status).toBe(201);
    expect((await lap({})).status).toBe(401);
  });

  it("follows a row in the table", async () => {
    db.rules = [{ subject: "user:driver", permission: "car.send", effect: "allow" }, { subject: "team:telemetry", permission: "driveday.edit", effect: "deny" }];
    expect((await racePlan(member)).status).toBe(200);
    expect((await lap(lead)).status).toBe(403);
  });

  it("uses the default matrix when it cannot read the rules", async () => {
    db.rules = [{ subject: "user:lead", permission: "car.send", effect: "deny" }];
    expect((await racePlan(lead)).status).toBe(403);
    db.down = true;
    // The team can still change the race plan, which is a file. A person outside it still cannot.
    expect((await racePlan(lead)).status).toBe(200);
    expect((await racePlan(member)).status).toBe(403);
  });
});

describe("/api/admin/access", () => {
  it("is for a person with access.manage only", async () => {
    expect((await accessRoute.GET(call("/api/admin/access", "GET", member))).status).toBe(403);
    expect((await setCell(member, { subject: "org", permission: "car.send", effect: "allow" })).status).toBe(403);
    expect((await accessRoute.GET(call("/api/admin/access", "GET", lead))).status).toBe(200);
  });

  it("records who changed a cell", async () => {
    const response = await setCell(lead, { subject: "User:Driver", permission: "car.send", effect: "allow" });
    expect(response.status).toBe(200);
    expect(await response.json()).toMatchObject({ subject: "user:driver", permission: "car.send", effect: "allow", changed_by: "lead" });
  });

  it.each([
    ["the telemetry team's access.manage", { subject: "team:telemetry", permission: "access.manage", effect: "deny" }],
    ["inherit on org", { subject: "org", permission: "car.send", effect: "inherit" }],
    ["an unknown permission", { subject: "org", permission: "car.drive", effect: "allow" }],
    ["an unknown effect", { subject: "org", permission: "car.send", effect: "maybe" }],
    ["a subject of the wrong form", { subject: "team:", permission: "car.send", effect: "allow" }],
    ["SQL in a subject", { subject: "user:x' OR '1'='1", permission: "car.send", effect: "allow" }],
  ])("refuses %s", async (_name, body) => {
    expect((await setCell(lead, body)).status).toBe(400);
    expect(db.query).not.toHaveBeenCalledWith(expect.stringContaining("INSERT"), expect.anything());
  });
});

// A write route that is not open to every signed-in person must wrap its handler in withPermission.
const OPEN: Record<string, string> = {
  "query/route.ts POST": "Reads data through the query gateway. Scripts also call it with QUERY_API_TOKEN.",
  "motec/export/route.ts POST": "Builds a download from stored data. It changes nothing that others see.",
  "motec/live/export-lap/route.ts POST": "Builds a download of one lap. It changes nothing that others see.",
  "motec/live/presence/route.ts POST": "Every trackside client sends its heartbeat here. The force action checks trackside.lead. The others check the person (tests/trackside/presence.test.ts).",
};

it("checks a permission in every write route that is not on the open list", () => {
  const api = join(__dirname, "../../src/app/api");
  const found: string[] = [];
  for (const file of readdirSync(api, { recursive: true, encoding: "utf8" }).filter((f) => f.endsWith("route.ts"))) {
    const source = readFileSync(join(api, file), "utf8");
    // A re-export would hide a handler from the search below.
    expect(source, file).not.toMatch(/export\s*\{/);
    for (const [, method, rest] of source.matchAll(/^export\s+(?:async\s+)?(?:function|const|let|var)\s+(POST|PUT|PATCH|DELETE)\b(.*)$/gm)) {
      const key = `${file} ${method}`;
      found.push(key);
      const permission = rest.match(/^ = withPermission\("([^"]+)"/)?.[1];
      if (key in OPEN) continue;
      expect(PERMISSIONS, `${key} needs withPermission or a place on the open list`).toContain(permission);
    }
  }
  expect(found.length).toBeGreaterThan(30);
  for (const key of Object.keys(OPEN)) expect(found, `${key} is on the open list but is not a write route`).toContain(key);
});
