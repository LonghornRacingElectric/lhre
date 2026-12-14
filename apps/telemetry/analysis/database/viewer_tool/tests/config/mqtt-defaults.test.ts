import { NextRequest } from "next/server";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GET } from "../../src/app/api/motec/live/config/route";
import { useDashSignals } from "../../src/lib/dash/dashSignals";

/* A default broker must be a host that the team controls. A public IP can go to a different owner, who then
   receives the dash commands and can send false car state. */

afterEach(() => vi.unstubAllEnvs());
afterEach(() => vi.unstubAllGlobals());

const dashBroker = () => renderToStaticMarkup(createElement(() => useDashSignals().brokerUrl));
const page = (url: string, stored: string | null = null) => {
  vi.stubGlobal("window", { location: new URL(url) });
  vi.stubGlobal("localStorage", { getItem: () => stored });
};

describe("dash broker default", () => {
  it("is localhost on the server and on an http page", () => {
    expect(dashBroker()).toBe("ws://localhost:8080");
    page("http://localhost:3001/trackside-live");
    expect(dashBroker()).toBe("ws://localhost:8080");
  });

  it("is the same origin on an https page", () => {
    page("https://viewer.test/trackside-live");
    expect(dashBroker()).toBe("wss://viewer.test/mqtt");
  });

  it("keeps the broker that the user saved", () => {
    page("http://localhost:3001/trackside-live", "ws://broker.test:8080");
    expect(dashBroker()).toBe("ws://broker.test:8080");
  });
});

describe("GET /api/motec/live/config", () => {
  const mqttHost = async () =>
    (await (await GET(new NextRequest("http://viewer.test/api/motec/live/config?source=orion"))).json()).mqtt_host;

  it("reports localhost unless LIVE_MQTT_HOST is set", async () => {
    vi.stubEnv("LIVE_MQTT_HOST", "");
    expect(await mqttHost()).toBe("localhost");
    vi.stubEnv("LIVE_MQTT_HOST", "broker.test");
    expect(await mqttHost()).toBe("broker.test");
  });
});
