// The Trackside page must not start to send to the dash because a heartbeat
// failed, and must stop when the sign-in ended. Run: npm run test:driveday
import { afterEach, expect, test, vi } from "vitest";
import { FIRST_PRESENCE, nextPresence, sendHeartbeat, type PresenceState } from "@/lib/trackside/usePresence";

/** The state after one heartbeat with this answer from the server. */
async function beat(state: PresenceState, answer: () => Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(answer));
  return nextPresence(state, await sendHeartbeat({ clientId: "me" }), "me", "Ana");
}
const says = (role: string) => async () => Response.json({ role, leader: "other", clients: 2 });

const signedOut = async () => Response.json({}, { status: 401 });

const failures: [string, () => Promise<Response>][] = [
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

test.each(["leader", "mirror", "full"])("a page with the role %s is read-only when the sign-in ended", async (role) => {
  const before = await beat(FIRST_PRESENCE, says(role));
  const after = await beat(before, signedOut);
  expect(after).toMatchObject({ role: "mirror", isMirror: true, signedOut: true });
  // Another failure does not give control back. A new sign-in does, if the server says so.
  for (const [, fail] of failures) expect(await beat(after, fail)).toEqual(after);
  expect(await beat(after, says("leader"))).toMatchObject({ role: "leader", isMirror: false, signedOut: false });
});

test("a page gets no control when the sign-in ended before its first heartbeat", async () => {
  expect(await beat(FIRST_PRESENCE, signedOut)).toMatchObject({ isMirror: true, signedOut: true });
});
