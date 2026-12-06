import { afterEach, describe, expect, it, vi } from "vitest";
import * as THREE from "three";
import { buildTire } from "../../src/lib/driveday/tire3d";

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
