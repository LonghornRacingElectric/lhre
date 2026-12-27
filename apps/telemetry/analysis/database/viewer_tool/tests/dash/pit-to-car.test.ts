// @vitest-environment jsdom
// What the pit sends to the driver's dash, read at the broker, where the car reads it.
import { readFileSync } from "node:fs";
import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { DashMessage } from "../../src/lib/dash/dashMessages";
import { useDashSignals, type DashSignals } from "../../src/lib/dash/dashSignals";

type Sent = { topic: string; payload: string; qos: number; retain: boolean };

/** The browser's end of the link. `sent` is what the broker received. */
class Link {
  connected = false;
  ended = false;
  sent: Sent[] = [];
  subscriptions: string[] = [];
  private handlers = new Map<string, Array<(...args: any[]) => void>>();
  constructor(readonly url: string) { links.push(this); }
  on(event: string, handler: (...args: any[]) => void) {
    this.handlers.set(event, [...(this.handlers.get(event) ?? []), handler]);
    return this;
  }
  emit(event: string, ...args: unknown[]) { act(() => this.handlers.get(event)?.forEach((handler) => handler(...args))); }
  publish(topic: string, payload: string, options: { qos?: number; retain?: boolean } = {}) {
    this.sent.push({ topic, payload, qos: options.qos ?? 0, retain: options.retain ?? false });
  }
  subscribe(topics: string[]) { this.subscriptions.push(...topics); }
  end() { this.ended = true; this.connected = false; }
  up() { this.connected = true; this.emit("connect"); }
  down() { this.connected = false; this.emit("close"); }
  fromCar(field: string, payload: string) { this.emit("message", `lhre/dash/${field}`, Buffer.from(payload)); }
  take() { return this.sent.splice(0); }
}

const links: Link[] = [];
vi.mock("mqtt", () => ({ default: { connect: (url: string) => new Link(url) } }));

let root: Root;
let pit: DashSignals;
const link = () => links[links.length - 1];
const send = (action: (signals: DashSignals) => unknown) => { act(() => { action(pit); }); return link().take(); };
const openPage = () => {
  root = createRoot(document.createElement("div"));
  act(() => root.render(createElement(() => { pit = useDashSignals(); return null; })));
};
const openLink = () => { act(() => pit.connect()); link().up(); link().take(); };

beforeEach(() => {
  (globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
  vi.useFakeTimers();
  links.length = 0;
  localStorage.clear();
  openPage();
});
afterEach(() => { act(() => root.unmount()); vi.useRealTimers(); vi.unstubAllGlobals(); });

const BOX: DashMessage = { id: "box", label: "Box", text: "BOX THIS LAP", icon: "flag", color: "#ff0000", durationS: 6 };

// `keeps`: the broker keeps the last one, so a car that reboots gets it again.
const CONTROLS: Array<[string, (signals: DashSignals) => unknown, string, boolean]> = [
  ["targetPower", (s) => s.publishTargetPower(32), "32", false],
  ["lapDelta", (s) => s.publishLapDelta(-0.45), "-0.45", false],
  ["energyDelta", (s) => s.publishEnergyDelta(3.2), "3.2", false],
  ["energyDeltaStatic", (s) => s.publishEnergyDeltaStatic(-1.5), "-1.5", false],
  ["lapsRemaining", (s) => s.publishLapsRemaining(15.3), "15.3", false],
  ["eventMode", (s) => s.publishEventMode(4), "4", false],
  ["lapTrigger", (s) => s.sendLap(7), "7", false],
  ["lapCount", (s) => s.publishLapCount(3), "3", false],
  ["lapReset", (s) => s.resetLapCounter(), "1", false],
  ["screen", (s) => s.publishScreen("park"), "park", false],
  ["sfGate", (s) => s.publishGate([30.39, -97.72, 30.38, -97.73]), "[30.39,-97.72,30.38,-97.73]", true],
  ["layout", (s) => s.publishLayout({ version: 1 }), '{"version":1}', true],
  ["parkLayout", (s) => s.publishParkLayout({ version: 2 }), '{"version":2}', true],
  ["drivingLayout", (s) => s.publishDrivingLayout({ version: 3 }), '{"version":3}', true],
  ["lapBudgetWh", (s) => s.publishLapBudget(210), "210", true],
  ["lapCardMs", (s) => s.publishLapCardMs(3999.6), "4000", true],
  ["messages", (s) => s.publishMessages([BOX]), JSON.stringify([BOX]), true],
];

it.each(CONTROLS)("sends %s once, in the form that the car reads", (field, action, payload, keeps) => {
  openLink();
  const sent = send(action);
  expect(sent).toHaveLength(1);
  expect(sent[0]).toMatchObject({ topic: `lhre/dash/${field}`, payload, retain: keeps });
});

it("sends only topics that the dash program handles", () => {
  const dashd = readFileSync("../../../../BEVO/dashd/main.rs", "utf8");
  for (const [field] of [...CONTROLS, ["message"]]) expect(dashd, `dashd does not read ${field}`).toContain(`"${field}"`);
});

it.each([
  ["a lap", (s: DashSignals) => s.sendLap(1)],
  ["a lap correction", (s: DashSignals) => s.publishLapCount(1)],
  ["a new session", (s: DashSignals) => s.resetLapCounter()],
  ["an event mode", (s: DashSignals) => s.publishEventMode(4)],
  ["the start line", (s: DashSignals) => s.publishGate([1, 2, 3, 4])],
])("asks the broker to confirm %s, because it goes out once", (_name, action) => {
  openLink();
  expect(send(action)[0].qos).toBe(1);
});

it("repeats a set-point each second, before the car calls it stale, and stops when it is withdrawn", () => {
  openLink();
  send((s) => { s.publishTargetPower(32); s.publishLapDelta(0); s.publishEnergyDelta(5); s.publishEnergyDeltaStatic(6); s.publishLapsRemaining(8); });
  act(() => { vi.advanceTimersByTime(3000); });
  const repeats = link().take();
  for (const [field, payload] of [["targetPower", "32"], ["lapDelta", "0"], ["energyDelta", "5"], ["energyDeltaStatic", "6"], ["lapsRemaining", "8"]]) {
    expect(repeats.filter((sent) => sent.topic === `lhre/dash/${field}`).map((sent) => sent.payload)).toEqual([payload, payload, payload]);
  }
  expect(send((s) => { s.publishLapDelta(null); s.publishEnergyDelta(null); s.publishEnergyDeltaStatic(null); s.publishLapsRemaining(null); })).toEqual([]);
  act(() => { vi.advanceTimersByTime(1000); });
  expect(link().take().map((sent) => sent.topic)).toEqual(["lhre/dash/targetPower"]);
});

it("gives the car the power budget as soon as the link returns", () => {
  openLink();
  send((s) => s.publishTargetPower(28));
  link().down();
  expect(pit.status).toBe("closed");
  link().up();
  expect(link().take()).toMatchObject([{ topic: "lhre/dash/targetPower", payload: "28" }]);
  expect(pit.status).toBe("connected");
});

it("numbers each lap card higher than the last, so that the car shows it", () => {
  openLink();
  expect(send((s) => s.sendLap(3))[0].payload).toBe("3");
  expect(send((s) => s.sendLap(3))[0].payload).toBe("4");
  expect(send((s) => s.sendLap())[0].payload).toBe("5");
  expect(send((s) => s.sendLap(9))[0].payload).toBe("9");
  expect(pit.lapsSent).toBe(9);
});

it("continues from the car's lap count after the page reloads", () => {
  openLink();
  link().fromCar("state", JSON.stringify({ lapCount: 11 }));
  expect(pit.dashState?.lapCount).toBe(11);
  expect(send((s) => s.sendLap(1))[0].payload).toBe("12");
  // An older count from the car must not pull the pit back.
  link().fromCar("state", JSON.stringify({ lapCount: 2 }));
  expect(send((s) => s.sendLap(1))[0].payload).toBe("13");
});

it("counts from the corrected number after a lap is removed", () => {
  openLink();
  send((s) => s.sendLap(6));
  expect(send((s) => s.publishLapCount(5))).toMatchObject([{ topic: "lhre/dash/lapCount", payload: "5" }]);
  expect(send((s) => s.sendLap(6))[0].payload).toBe("6");
  expect(send((s) => s.publishLapCount(-2))[0].payload).toBe("0");
  send((s) => s.resetLapCounter());
  expect(send((s) => s.sendLap(1))[0].payload).toBe("1");
});

it("sends a missed lap again without a new number", () => {
  openLink();
  send((s) => s.sendLap(4));
  expect(send((s) => s.republishLap(4))).toMatchObject([{ topic: "lhre/dash/lapTrigger", payload: "4", qos: 1 }]);
  expect(pit.lapsSent).toBe(4);
  expect(send((s) => { s.republishLap(0); s.republishLap(NaN); })).toEqual([]);
});

it("fires a driver message once with its own time on screen, and can clear it", () => {
  openLink();
  vi.setSystemTime(5000);
  const [fired] = send((s) => s.sendMessage(BOX));
  expect(fired).toMatchObject({ topic: "lhre/dash/message", retain: false });
  expect(JSON.parse(fired.payload)).toEqual({ at: 5000, durationS: 6, msg: BOX });
  expect(JSON.parse(send((s) => s.sendMessage(BOX, 0))[0].payload).durationS).toBe(0);
  expect(JSON.parse(send((s) => s.clearMessage())[0].payload)).toEqual({ at: 5000, clear: true });
  expect(send((s) => s.publishScreen(null))[0].payload).toBe("auto");
});

it("says that a send failed while the link is down", () => {
  openLink();
  link().down();
  const results: unknown[] = [];
  const sent = send((s) => results.push(
    s.publishLayout({}), s.publishParkLayout({}), s.publishDrivingLayout({}), s.publishLapBudget(1), s.publishLapCardMs(1),
    s.publishMessages([]), s.sendMessage(BOX), s.clearMessage(), s.publishScreen("park"),
  ));
  expect(results).toEqual(Array(9).fill(false));
  expect(sent).toEqual([]);
});

it("shows what the car heard, and ignores a broken frame", () => {
  openLink();
  expect(link().subscriptions).toEqual(["lhre/dash/state", "lhre/dash/ack/#"]);
  vi.setSystemTime(9000);
  link().fromCar("ack/targetPower", "32");
  link().fromCar("ack/lapTrigger", "7");
  link().fromCar("ack/sfGate", "[1,2,3,4]");
  link().fromCar("state", JSON.stringify({ lapCount: 7, speed: 21.5 }));
  vi.setSystemTime(12000);
  link().fromCar("state", "{");
  link().fromCar("ack/targetPower", "junk");
  expect(pit.acks).toEqual({ targetPower: { value: 32, at: 9000 }, lapTrigger: { value: 7, at: 9000 }, sfGate: { at: 9000 } });
  expect(pit.dashState?.speed).toBe(21.5);
  expect(pit.lastStateAt).toBe(9000);
});

it("reports a refused link", () => {
  act(() => pit.connect());
  expect(pit.status).toBe("connecting");
  link().emit("error", new Error("refused"));
  link().down();
  expect([pit.status, pit.error]).toEqual(["error", "refused"]);
});

it("keeps one link and goes quiet when the page closes", () => {
  openLink();
  const first = link();
  send((s) => s.publishTargetPower(30));
  openLink();
  expect(first.ended).toBe(true);
  act(() => pit.disconnect());
  expect(link().ended).toBe(true);
  openLink();
  act(() => root.unmount());
  act(() => { vi.advanceTimersByTime(3000); });
  expect(links.flatMap((each) => each.take())).toEqual([]);
  expect(link().ended).toBe(true);
  openPage();
});

it("uses the secure path on a secure page, even after a plain address was saved", () => {
  localStorage.setItem("dash-signal-broker", "ws://old-broker:8080");
  vi.stubGlobal("location", { protocol: "https:", host: "pit.example" });
  act(() => root.unmount());
  openPage();
  act(() => pit.connect());
  expect(link().url).toBe("wss://pit.example/mqtt");
  act(() => pit.setBrokerUrl("wss://spare.example/mqtt"));
  act(() => root.unmount());
  openPage();
  act(() => pit.connect());
  expect(link().url).toBe("wss://spare.example/mqtt");
});
