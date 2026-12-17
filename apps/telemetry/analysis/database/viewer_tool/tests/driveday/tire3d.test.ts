import { afterEach, describe, expect, it, vi } from "vitest";
import * as THREE from "three";
import { buildTire, faceCenter, outerSide, treadPoint } from "../../src/lib/driveday/tire3d";

afterEach(() => vi.unstubAllGlobals());

describe("3D tire temperature colors", () => {
  it("keeps missing temperatures neutral and accepts measured temperatures later", () => {
    vi.stubGlobal("document", {
      createElement: () => ({
        width: 0,
        height: 0,
        getContext: () => ({
          fillRect() {}, beginPath() {}, moveTo() {}, lineTo() {}, stroke() {},
          set fillStyle(_value: string) {}, set strokeStyle(_value: string) {},
          set lineWidth(_value: number) {}, set lineCap(_value: string) {},
        }),
      }),
    });
    const rig = buildTire("FL");
    try {
      const tread = rig.group.children[0].children[0] as THREE.Mesh;
      const colors = tread.geometry.getAttribute("color");
      const neutral = new THREE.Color().setHSL(215 / 360, 8 / 100, 30 / 100);
      expect(colors.getX(0)).toBeCloseTo(neutral.r, 5);
      expect(colors.getY(0)).toBeCloseTo(neutral.g, 5);
      expect(colors.getZ(0)).toBeCloseTo(neutral.b, 5);

      rig.setTemps({ inner: 80, mid: 80, outer: 80 });
      rig.tick(0.016);
      expect(colors.getX(0)).not.toBeCloseTo(neutral.r, 4);
    } finally {
      rig.dispose();
    }
  });
});

const stubCanvas = () => vi.stubGlobal("document", {
  createElement: () => ({
    width: 0,
    height: 0,
    getContext: () => ({
      fillRect() {}, beginPath() {}, moveTo() {}, lineTo() {}, stroke() {},
      set fillStyle(_value: string) {}, set strokeStyle(_value: string) {},
      set lineWidth(_value: number) {}, set lineCap(_value: string) {},
    }),
  }),
});

describe("3D tire geometry and selection", () => {
  it("puts the outer face, the outer tread edge and the camera on the same side of each tire", () => {
    for (const corner of ["FL", "RL", "FR", "RR"] as const) {
      const outerEdge = treadPoint(corner, -1)[0], innerEdge = treadPoint(corner, 1)[0];
      const side = outerSide(corner);
      expect(Math.sign(outerEdge)).toBe(side);
      expect(Math.sign(innerEdge)).toBe(-side);
      expect(Math.sign(faceCenter(corner)[0])).toBe(side);
      expect(Math.abs(faceCenter(corner)[0])).toBeGreaterThan(Math.abs(outerEdge));
      expect(treadPoint(corner, 0)[0]).toBeCloseTo(0, 9);
    }
    expect(outerSide("FL")).toBe(-1);
    expect(outerSide("RR")).toBe(1);
  });

  it("shows the selection marker only while a tire is selected", () => {
    stubCanvas();
    const rig = buildTire("FR");
    try {
      const visibility = () => { const v: boolean[] = []; rig.group.traverse((o) => v.push(o.visible)); return v; };
      rig.setSelected(false);
      const off = visibility();
      rig.setSelected(true);
      const on = visibility();
      expect(on).not.toEqual(off);
      expect(on.filter(Boolean).length).toBe(off.filter(Boolean).length + 1);
      rig.setSelected(false);
      expect(visibility()).toEqual(off);
    } finally {
      rig.dispose();
    }
  });

  it("colours the middle of the tread from a mid-only reading and leaves missing edges neutral", () => {
    stubCanvas();
    const rig = buildTire("FL");
    try {
      const tread = rig.group.children[0].children[0] as THREE.Mesh;
      const pos = tread.geometry.getAttribute("position"), col = tread.geometry.getAttribute("color");
      tread.geometry.computeBoundingBox();
      const size = tread.geometry.boundingBox!.getSize(new THREE.Vector3());
      const axis = [size.x, size.y, size.z].indexOf(Math.min(size.x, size.y, size.z)); // the axle is the narrow direction
      const half = [size.x, size.y, size.z][axis] / 2;
      const neutral = new THREE.Color().setHSL(215 / 360, 8 / 100, 30 / 100);
      rig.setTemps({ inner: null, mid: 80, outer: null }, true);
      rig.tick(0.016);
      let mid = -1, edge = -1;
      for (let i = 0; i < pos.count; i++) {
        const a = Math.abs(pos.getComponent(i, axis));
        if (mid < 0 && a < half * 0.05) mid = i;
        if (edge < 0 && a > half * 0.97) edge = i;
      }
      expect(mid).toBeGreaterThanOrEqual(0);
      expect(edge).toBeGreaterThanOrEqual(0);
      expect(col.getX(mid)).not.toBeCloseTo(neutral.r, 3);
      expect(col.getX(edge)).toBeCloseTo(neutral.r, 3);
    } finally {
      rig.dispose();
    }
  });
});
