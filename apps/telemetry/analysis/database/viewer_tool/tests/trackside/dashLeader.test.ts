import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useDashSignals, type DashSignals } from "../../src/lib/dash/dashSignals";

/* Only the leader of the live session may send to the car's dash. A leader that becomes a mirror stays connected. */

const broker = vi.hoisted(() => ({ connect: vi.fn() }));
vi.mock("mqtt", () => ({ default: broker }));

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("window", { location: new URL("https://viewer.test/trackside-live"), setInterval, clearInterval });
  vi.stubGlobal("localStorage", { getItem: () => null });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("stops the keepalive of a page that is no longer the leader", () => {
  const sent: string[] = [];
  broker.connect.mockReturnValue({ on: vi.fn(), end: vi.fn(), publish: (topic: string, value: string) => sent.push(`${topic.replace("lhre/dash/", "")} ${value}`) });
  let dash!: DashSignals;
  renderToStaticMarkup(createElement(() => { dash = useDashSignals(); return null; }));
  const inOneSecond = () => { sent.length = 0; vi.advanceTimersByTime(1000); return sent; };

  dash.connect();
  dash.publishTargetPower(40);
  dash.publishLapDelta(0.5);
  dash.publishEnergyDelta(12);
  dash.publishEnergyDeltaStatic(8);
  dash.publishLapsRemaining(9);
  expect(inOneSecond()).toEqual(["targetPower 40", "lapDelta 0.5", "energyDelta 12", "energyDeltaStatic 8", "lapsRemaining 9"]);
  dash.stopKeepalive();
  expect(inOneSecond()).toEqual([]);
  dash.publishTargetPower(45); // The page leads again.
  expect(inOneSecond()).toEqual(["targetPower 45"]);
});

it("checks isMirror in every effect of the live page that sends to the dash", () => {
  const path = new URL("../../src/app/trackside-live/TracksideApp.tsx", import.meta.url);
  const file = ts.createSourceFile("TracksideApp.tsx", readFileSync(path, "utf8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const effects: { sends: string; body: string; inputs: string }[] = [];
  const visit = (node: ts.Node) => {
    if (ts.isCallExpression(node) && node.expression.getText() === "useEffect") {
      const [body, inputs] = node.arguments.map((argument) => argument.getText());
      const sends = body.match(/dashSignals\.((?:publish|republish|send|reset|clear|stop)\w*)\(/);
      if (sends) effects.push({ sends: sends[1], body, inputs });
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  expect(effects.map((effect) => effect.sends)).toEqual(expect.arrayContaining(["stopKeepalive", "publishTargetPower", "publishLapBudget", "sendLap"]));
  for (const { sends, body, inputs } of effects) {
    expect(body, `the effect that calls ${sends}`).toMatch(/if \(!?isMirror\b/);
    expect(inputs, `the inputs of the effect that calls ${sends}`).toMatch(/\bisMirror\b/);
  }
});
