// The Trackside page must not start to send to the dash because a heartbeat
// failed. Run: npm run test:driveday
import { afterEach, expect, test, vi } from "vitest";
import { FIRST_PRESENCE, nextPresence, sendHeartbeat, type PresenceState } from "@/lib/trackside/usePresence";

/** The state after one heartbeat with this answer from the server. */
async function beat(state: PresenceState, answer: () => Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(answer));
  return nextPresence(state, await sendHeartbeat({ clientId: "me" }), "me", "Ana");
}
const says = (role: string) => async () => Response.json({ role, leader: "other", clients: 2 });

const failures: [string, () => Promise<Response>][] = [
  ["the sign-in ended (401 with an empty object)", async () => Response.json({}, { status: 401 })],
  ["the viewer restarts (502)", async () => new Response("<html>Bad Gateway</html>", { status: 502 })],
  ["the answer is not JSON", async () => new Response("<html>Sign in</html>")],
  ["the network is down", async () => { throw new TypeError("fetch failed"); }],
];

afterEach(() => vi.unstubAllGlobals());

test.each(failures)("a mirror stays a mirror when %s", async (_, fail) => {
  for (const role of ["mirror", "full"]) {
    const mirror = await beat(FIRST_PRESENCE, says(role));
    expect(mirror).toMatchObject({ role, isMirror: true, leader: "other" });
    expect(await beat(mirror, fail)).toEqual(mirror);
  }
});

test.each(failures)("the leader keeps control when %s", async (_, fail) => {
  const leader = await beat(FIRST_PRESENCE, says("leader"));
  expect(await beat(leader, fail)).toEqual(leader);
});

test.each(failures)("a person alone gets control when %s at the first heartbeat", async (_, fail) => {
  expect(await beat(FIRST_PRESENCE, fail)).toMatchObject({ role: "leader", isMirror: false });
});

test("a mirror gets control only when the server says so", async () => {
  const mirror = await beat(FIRST_PRESENCE, says("mirror"));
  expect(await beat(mirror, says("leader"))).toMatchObject({ role: "leader", isMirror: false, name: "Ana", clientId: "me" });
});
