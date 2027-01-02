// @vitest-environment jsdom
// One failed /api/me request must not leave Trackside read-only until a reload.
// Run: npm run test:driveday
import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Me } from "@/lib/permissions";
import { useUser } from "@/lib/useUser";

const ana: Me = { name: "ana", teams: ["telemetry"], permissions: ["car.send"] };
const answers = vi.fn<() => Promise<Response>>();
let root: Root;
let user: Me | null;

function Page() {
  user = useUser();
  return null;
}
const open = () => act(async () => root.render(createElement(Page)));
const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", answers);
  vi.useFakeTimers();
  answers.mockReset().mockImplementation(async () => Response.json(ana));
  user = null;
  root = createRoot(document.createElement("div"));
});

afterEach(async () => {
  await act(async () => root.unmount());
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test.each<[string, () => Promise<Response>]>([
  ["the network is down", async () => { throw new TypeError("fetch failed"); }],
  ["the viewer restarts (502)", async () => new Response("<html>Bad Gateway</html>", { status: 502 })],
  ["the answer is not JSON", async () => new Response("<html>Sign in</html>")],
  ["the sign-in ended (401)", async () => Response.json({}, { status: 401 })],
])("the page asks again when %s", async (_, fail) => {
  answers.mockImplementationOnce(fail).mockImplementationOnce(fail);
  await open();
  expect(user).toBeNull();
  await wait(5000);
  expect(user).toBeNull();
  await wait(5000);
  expect(user).toEqual(ana);
  // It stops when it has an answer.
  await wait(60_000);
  expect(answers).toHaveBeenCalledTimes(3);
});

test("no sign-in proxy (`npm run dev`) is an answer, not a failure", async () => {
  answers.mockImplementation(async () => Response.json(null));
  await open();
  await wait(60_000);
  expect(user).toBeNull();
  expect(answers).toHaveBeenCalledTimes(1);
});

test("a closed page does not ask again", async () => {
  answers.mockImplementation(async () => { throw new TypeError("fetch failed"); });
  await open();
  await act(async () => root.unmount());
  await wait(60_000);
  expect(answers).toHaveBeenCalledTimes(1);
});
