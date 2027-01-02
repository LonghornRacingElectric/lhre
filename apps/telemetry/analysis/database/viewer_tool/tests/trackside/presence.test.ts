import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* Who can lead a live session. The access rules are empty here, so only `engineer` has trackside.lead. */

vi.mock("@/lib/db-telemetry", () => ({ default: { query: async () => ({ rows: [] }) } }));

const SECRET = "proxy-secret";
const TEAM = ["engineer"];
const AWAY_MS = 13_000;
type Answer = { role: string; leader: string | null; startedSession?: string | null; requests: { id: string; name: string }[]; leaderAway: boolean };
let route: typeof import("../../src/app/api/motec/live/presence/route");
let cacheDir: string;

/** Load the route with no clients, as after a restart of the viewer. The files stay. */
async function restart() {
  delete (globalThis as { __livePresenceV2?: unknown }).__livePresenceV2;
  vi.resetModules();
  route = await import("../../src/app/api/motec/live/presence/route");
}

/** One request of a person's browser. A browser keeps the same clientId for each tab and each login. */
async function send(login: string, clientId: string, body: object = {}): Promise<Answer> {
  vi.advanceTimersByTime(1); // The first client leads, so no two requests come at the same time.
  const headers = { authorization: `Basic ${btoa(`${login}:${SECRET}`)}`, "x-telemetry-role": TEAM.includes(login) ? "Admin" : "Viewer" };
  const request = new NextRequest("https://viewer.test/api/motec/live/presence", { method: "POST", headers, body: JSON.stringify({ clientId, ...body }) });
  return (await route.POST(request)).json();
}

beforeEach(async () => {
  cacheDir = mkdtempSync(join(tmpdir(), "presence-"));
  vi.stubEnv("SIGN_IN_PROXY_SECRET", SECRET);
  vi.stubEnv("CACHE_DIR", cacheDir);
  vi.useFakeTimers({ toFake: ["Date"], now: 1_700_000_000_000 });
  await restart();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  rmSync(cacheDir, { recursive: true, force: true });
});

describe("a person cannot act as another person's client", () => {
  beforeEach(async () => {
    await send("engineer", "laptop");
    expect(await send("driver", "phone")).toMatchObject({ role: "mirror" });
  });

  it.each([
    ["give themselves the lead", { action: "grant", target: "driver/phone" }],
    ["give themselves the lead with the plain clientId", { action: "grant", target: "phone" }],
    ["lock the lead", { action: "lock" }],
    ["make the leader leave", { leave: true }],
    ["start a session", { action: "start", session: "sess-2" }],
  ])("to %s", async (_name, body) => {
    // Every client can read the leader's id, so try it as it is and without the login.
    const { leader } = await send("driver", "phone");
    for (const clientId of [leader!, "laptop"]) {
      await send("driver", clientId, body);
      await send("driver", clientId, { leave: true });
    }
    expect(await send("engineer", "laptop")).toMatchObject({ role: "leader", locked: false });
    expect(await send("driver", "phone")).toMatchObject({ role: "mirror", startedSession: null });
  });
});

it("moves the lead when the leader grants a request", async () => {
  await send("engineer", "laptop");
  await send("driver", "phone", { action: "request" });
  const { requests } = await send("engineer", "laptop");
  expect(requests.map((r) => r.id)).toEqual(["driver/phone"]);
  await send("engineer", "laptop", { action: "grant", target: requests[0].id });
  expect(await send("driver", "phone")).toMatchObject({ role: "leader" });
  expect(await send("engineer", "laptop")).toMatchObject({ role: "mirror" });
});

describe("one person", () => {
  it("is one client with two tabs of a browser, and keeps the lead", async () => {
    await send("engineer", "laptop");
    await send("driver", "phone");
    for (let i = 0; i < 5; i++) {
      vi.advanceTimersByTime(4000);
      for (const _tab of [1, 2]) expect(await send("engineer", "laptop")).toMatchObject({ role: "leader", clients: 2 });
      expect(await send("driver", "phone")).toMatchObject({ role: "mirror" });
    }
  });

  it("is two clients with two computers, and moves the lead between them", async () => {
    expect(await send("driver", "laptop")).toMatchObject({ role: "leader" });
    expect(await send("driver", "phone", { action: "request" })).toMatchObject({ role: "mirror", clients: 2 });
    await send("driver", "laptop", { action: "grant", target: "driver/phone" });
    expect(await send("driver", "phone")).toMatchObject({ role: "leader" });
  });

  it("does not get the lead of the last person on a shared computer", async () => {
    await send("engineer", "pit-laptop", { action: "lock" });
    expect(await send("driver", "pit-laptop")).toMatchObject({ role: "mirror", leaderName: "" });
  });
});

describe("the person who started the session", () => {
  beforeEach(async () => {
    await send("starter", "laptop");
    expect(await send("starter", "laptop", { action: "start", session: "sess-1" })).toMatchObject({ role: "leader", startedSession: "sess-1" });
  });

  it("takes control back after a break, also on another computer", async () => {
    vi.advanceTimersByTime(AWAY_MS);
    expect(await send("driver", "phone")).toMatchObject({ role: "leader", startedSession: null });
    for (const clientId of ["laptop", "phone"]) {
      expect(await send("starter", clientId)).toMatchObject({ startedSession: "sess-1" });
      expect(await send("starter", clientId, { action: "claim_starter" })).toMatchObject({ role: "leader" });
    }
  });

  it("takes control back after a restart of the viewer", async () => {
    await restart();
    expect(await send("driver", "phone")).toMatchObject({ role: "leader" });
    expect(await send("starter", "laptop")).toMatchObject({ role: "mirror", startedSession: "sess-1" });
    expect(await send("starter", "laptop", { action: "claim_starter" })).toMatchObject({ role: "leader" });
  });

  it("is the only person who can claim it", async () => {
    // The saved session is open to every person with driveday.edit, so it cannot say who the starter is.
    const { writeSessionCache } = await import("../../src/lib/trackside/sessionCache");
    await writeSessionCache({ sessionInfo: { id: "sess-1", starterId: "phone" }, session: "sess-1", login: "driver" });
    for (const person of ["driver", "engineer"]) {
      expect(await send(person, "phone", { action: "claim_starter" })).toMatchObject({ role: "mirror", leader: "starter/laptop" });
    }
  });

  it("does not take a locked lead", async () => {
    await send("engineer", "tablet", { action: "force" });
    await send("engineer", "tablet", { action: "lock" });
    expect(await send("starter", "laptop", { action: "claim_starter" })).toMatchObject({ role: "mirror", leader: "engineer/tablet" });
    vi.advanceTimersByTime(AWAY_MS);
    expect(await send("starter", "laptop")).toMatchObject({ role: "mirror", leaderAway: true });
    expect(await send("starter", "laptop", { action: "claim_starter" })).toMatchObject({ role: "leader" });
  });

  it("changes when the next leader starts a session", async () => {
    await send("engineer", "tablet", { action: "force" });
    expect(await send("engineer", "tablet", { action: "start", session: "sess-2" })).toMatchObject({ startedSession: "sess-2" });
    expect(await send("starter", "laptop", { action: "claim_starter" })).toMatchObject({ role: "mirror", startedSession: null });
  });
});

it("lets a person with the right to the lead in when the viewer limit is reached", async () => {
  await send("starter", "laptop");
  await send("starter", "laptop", { action: "start", session: "sess-1" });
  vi.advanceTimersByTime(AWAY_MS);
  for (const person of ["driver", "guest", "alum"]) await send(person, "phone");
  // Three people watch. Everyone else can only watch too, also with the same actions.
  for (const action of ["force", "claim_starter", "request", "take"]) {
    expect(await send("fan", "phone", { action })).toMatchObject({ role: "full", leader: "driver/phone" });
  }
  expect(await send("starter", "laptop")).toMatchObject({ role: "full", startedSession: "sess-1" });
  expect(await send("starter", "laptop", { action: "claim_starter" })).toMatchObject({ role: "leader" });
  expect(await send("engineer", "laptop")).toMatchObject({ role: "full" });
  expect(await send("engineer", "laptop", { action: "force" })).toMatchObject({ role: "leader" });
  expect(await send("engineer", "laptop")).toMatchObject({ role: "leader", clients: 5 });
});

it("refuses a request that did not come through the sign-in", async () => {
  const request = new NextRequest("https://viewer.test/api/motec/live/presence", { method: "POST", body: JSON.stringify({ clientId: "phone" }) });
  expect((await route.POST(request)).status).toBe(401);
  expect(await send("engineer", "laptop")).toMatchObject({ role: "leader", clients: 1 });
});
