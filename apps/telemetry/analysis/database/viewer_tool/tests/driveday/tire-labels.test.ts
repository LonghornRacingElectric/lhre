import { createElement, Fragment, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, expect, it, vi } from "vitest";

const seen = vi.hoisted(() => ({ portals: [] as unknown[], container: { id: "canvas-container" } }));

vi.mock("@react-three/fiber", () => {
  const state = { gl: { domElement: { parentElement: seen.container } }, controls: null, camera: {} };
  return {
    Canvas: ({ children }: { children: ReactNode }) => createElement(Fragment, null, children),
    useFrame: () => {},
    useThree: (pick: (s: typeof state) => unknown) => pick(state),
  };
});
vi.mock("@react-three/drei", () => ({
  Html: ({ portal }: { portal?: { current: unknown } }) => { seen.portals.push(portal?.current); return null; },
  OrbitControls: () => null,
}));
vi.mock("@/components/driveday/panels/CarModel", () => ({ default: () => null, CAR_X: 2.35, CAR_Z: 3 }));
vi.mock("@/lib/driveday/tire3d", async (original) => ({
  ...(await original<typeof import("@/lib/driveday/tire3d")>()),
  buildTire: () => ({ group: {}, tick: () => {} }),
}));

import { CarStage, TireStage } from "@/components/driveday/panels/Tire3D";

const reading = { psi: 12, temp: { inner: 80, mid: 80, outer: 80 } };

beforeEach(() => { seen.portals.length = 0; });

// Without a fixed container, react-three-fiber 9.8 and later drops the first label of each scene.
it("pins the four labels of the whole car to the canvas container", () => {
  const all = { FL: reading, FR: reading, RL: reading, RR: reading };
  renderToStaticMarkup(createElement(CarStage, { reading: all, selected: null, onSelect: () => {} }));
  expect(seen.portals).toEqual([seen.container, seen.container, seen.container, seen.container]);
});

it("pins the label of the single tire to the canvas container", () => {
  renderToStaticMarkup(createElement(TireStage, { corner: "FL", reading, other: reading }));
  expect(seen.portals).toEqual([seen.container]);
});
