/* A procedural 3D tire and wheel for LAPDOG's tire viewer.
   Plain three.js (no React) so it can be tested and previewed on its own. Units: tire outer radius = 1.

   The tire is built around the local Y axis, then the whole rig is turned so the axle runs along world X.
   Tread colour comes from the inner / middle / outer temperatures; a gauge ring on the outer face shows pressure. */

import * as THREE from "three";
import { heatHsl, type Corner, type TireTemps } from "./tires";

export const TIRE_RADIUS = 1;
const W = 0.62; // overall width
const RIM_R = 0.56;
const TREAD_HALF = W * 0.38;
const SEG = 128;
const PSI_MIN = 8, PSI_MAX = 18;

type Pt = [number, number]; // [radius, y along the axle]

function bezier(p0: Pt, p1: Pt, p2: Pt, n: number): Pt[] {
  const out: Pt[] = [];
  for (let i = 0; i <= n; i++) {
    const t = i / n, a = (1 - t) * (1 - t), b = 2 * (1 - t) * t, c = t * t;
    out.push([a * p0[0] + b * p1[0] + c * p2[0], a * p0[1] + b * p1[1] + c * p2[1]]);
  }
  return out;
}
const lathe = (pts: Pt[]) => new THREE.LatheGeometry(pts.map(([r, y]) => new THREE.Vector2(r, y)), SEG);

/** Tread crown: slightly domed, with three circumferential grooves. */
function crownProfile(): Pt[] {
  const pts: Pt[] = [];
  const n = 96;
  for (let i = 0; i <= n; i++) {
    const y = -TREAD_HALF + (2 * TREAD_HALF * i) / n;
    const x = y / TREAD_HALF;
    let r = TIRE_RADIUS - 0.03 * x * x;
    for (const g of [-0.34, 0, 0.34]) {
      const d = Math.abs(x - g);
      if (d < 0.055) r -= 0.022 * (1 - (d / 0.055) ** 2);
    }
    pts.push([r, y]);
  }
  return pts;
}
/** Sidewall from the tread shoulder, bulging out, down to the bead on the rim. side = -1 or +1. */
function wallProfile(side: -1 | 1, bulge: number): Pt[] {
  const edge = crownProfile()[side < 0 ? 0 : 96];
  const bead: Pt = [RIM_R + 0.015, side * W * 0.42];
  const ctrl: Pt = [0.78, side * (W * 0.5 + bulge)];
  const pts = bezier(edge, ctrl, bead, 28);
  return side < 0 ? pts : pts.reverse();
}

/** Chevron tread pattern used as a bump map. */
function treadTexture(): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = 128; c.height = 128;
  const g = c.getContext("2d")!;
  g.fillStyle = "#808080"; g.fillRect(0, 0, 128, 128);
  g.strokeStyle = "#101010"; g.lineWidth = 7; g.lineCap = "round";
  g.beginPath();
  for (let k = -1; k < 3; k++) { g.moveTo(0, 32 + k * 64); g.lineTo(64, k * 64); g.lineTo(128, 32 + k * 64); }
  g.stroke();
  const tex = new THREE.CanvasTexture(c);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(54, 1);
  return tex;
}

const smooth = (t: number) => t * t * (3 - 2 * t);

/** Temperature at position u across the tread, -1 = outer edge, +1 = inner edge. */
function tempAt(u: number, t: [number | null, number | null, number | null]): number | null {
  const [outer, mid, inner] = t;
  if (u <= -0.67) return outer;
  if (u >= 0.67) return inner;
  if (mid == null) return null;
  // A measured middle stays visible across the middle zone even when an edge is missing; the missing edge zone itself stays neutral.
  if (u < 0) return outer != null ? outer + (mid - outer) * smooth((u + 0.67) / 0.67) : mid;
  return inner != null ? mid + (inner - mid) * smooth(u / 0.67) : mid;
}

function mixAt(u: number, values: [number, number, number]): number {
  const [outer, mid, inner] = values;
  if (u <= -0.67) return outer;
  if (u >= 0.67) return inner;
  if (u < 0) return outer + (mid - outer) * smooth((u + 0.67) / 0.67);
  return mid + (inner - mid) * smooth(u / 0.67);
}

/** World-space point (tire centred at the origin, axle along X) on top of the tread at position u across it:
    -1 is the outer edge, +1 the inner edge, so readouts can be pinned to the inner, middle and outer thirds. */
export function treadPoint(corner: Corner, u: number): [number, number, number] {
  const innerSign = corner.endsWith("L") ? -1 : 1;
  return [-innerSign * u * (W / 2), TIRE_RADIUS * 0.985, 0];
}
/** World-space point just outside the outer face, in line with the hub. */
export function faceCenter(corner: Corner): [number, number, number] {
  const outerSign = corner.endsWith("L") ? 1 : -1;
  return [-outerSign * (W / 2 + 0.1), 0, 0];
}
/** Which way the camera should sit to look at the outer face (the one with the rim and gauge): -1 = -x, +1 = +x. */
export function outerSide(corner: Corner): -1 | 1 {
  return corner.endsWith("L") ? -1 : 1;
}

export interface TireRig {
  group: THREE.Group;
  setTemps(t: TireTemps, snap?: boolean): void;
  setPsi(psi: number | null): void;
  setSelected(on: boolean): void;
  /** Advance animation: wheel spin and colour easing. */
  tick(dt: number, spin?: number): void;
  dispose(): void;
}

export function buildTire(corner: Corner, accent = "#4aa3ff"): TireRig {
  const left = corner.endsWith("L");
  /* local +y points toward the car's centreline on right tires and away from it on left tires */
  const innerSign = left ? -1 : 1;
  const outerSign = -innerSign;
  const disposables: { dispose(): void }[] = [];
  const track = <T extends { dispose(): void }>(o: T): T => { disposables.push(o); return o; };

  const group = new THREE.Group();
  group.rotation.z = Math.PI / 2; // axle along world X
  const spinner = new THREE.Group();
  group.add(spinner);

  /* rubber */
  const tex = track(treadTexture());
  const treadMat = track(new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.78, metalness: 0.04, bumpMap: tex, bumpScale: 2.4, side: THREE.DoubleSide }));
  const wallMat = track(new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.92, metalness: 0, side: THREE.DoubleSide }));
  const glowMat = track(new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.22, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide }));

  const treadGeo = track(lathe(crownProfile()));
  const wallL = track(lathe(wallProfile(-1, 0.03)));
  const wallR = track(lathe(wallProfile(1, 0.03)));
  const tread = new THREE.Mesh(treadGeo, treadMat);
  const glow = new THREE.Mesh(treadGeo, glowMat);
  glow.scale.setScalar(1.004);
  spinner.add(tread, glow, new THREE.Mesh(wallL, wallMat), new THREE.Mesh(wallR, wallMat));

  /* wheel */
  const metal = track(new THREE.MeshStandardMaterial({ color: 0xdcd3c0, roughness: 0.38, metalness: 0.55, side: THREE.DoubleSide }));
  const dark = track(new THREE.MeshStandardMaterial({ color: 0x20262c, roughness: 0.6, metalness: 0.5, side: THREE.DoubleSide }));
  const barrel = track(lathe([[RIM_R + 0.012, -W * 0.36], [RIM_R - 0.012, -W * 0.3], [RIM_R - 0.07, -W * 0.22], [RIM_R - 0.07, W * 0.22], [RIM_R - 0.012, W * 0.3], [RIM_R + 0.012, W * 0.36]]));
  spinner.add(new THREE.Mesh(barrel, metal));
  const face = track(new THREE.CylinderGeometry(RIM_R - 0.06, RIM_R - 0.06, 0.02, 48));
  const faceMesh = new THREE.Mesh(face, dark);
  faceMesh.position.y = outerSign * W * 0.12;
  spinner.add(faceMesh);
  const spokeGeo = track(new THREE.BoxGeometry(0.1, 0.045, 0.43));
  for (let k = 0; k < 5; k++) {
    const a = (k / 5) * Math.PI * 2;
    const m = new THREE.Mesh(spokeGeo, metal);
    m.position.set(Math.sin(a) * 0.29, outerSign * W * 0.14, Math.cos(a) * 0.29);
    m.rotation.y = a;
    spinner.add(m);
  }
  const hubGeo = track(new THREE.CylinderGeometry(0.13, 0.13, 0.09, 32));
  const hub = new THREE.Mesh(hubGeo, metal);
  hub.position.y = outerSign * W * 0.14;
  spinner.add(hub);
  const nutGeo = track(new THREE.CylinderGeometry(0.025, 0.025, 0.05, 6));
  for (let k = 0; k < 5; k++) {
    const a = (k / 5) * Math.PI * 2 + 0.3;
    const n = new THREE.Mesh(nutGeo, dark);
    n.position.set(Math.sin(a) * 0.075, outerSign * W * 0.19, Math.cos(a) * 0.075);
    spinner.add(n);
  }

  /* selection outline (a faint ring around the tread) */
  const selGeo = track(new THREE.TorusGeometry(1.06, 0.012, 8, 96));
  const selMat = track(new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.9 }));
  const sel = new THREE.Mesh(selGeo, selMat);
  sel.rotation.x = Math.PI / 2;
  sel.visible = false;
  group.add(sel);

  /* colours: [outer, mid, inner] current and target, eased in tick() */
  const shown: [number | null, number | null, number | null] = [null, null, null];
  let goal: [number | null, number | null, number | null] = [null, null, null];
  let shownMix: [number, number, number] = [0, 0, 0];
  let goalMix: [number, number, number] = [0, 0, 0];
  const colorOf = new THREE.Color();
  const neutralColor = new THREE.Color().setHSL(215 / 360, 8 / 100, 30 / 100);
  const wallColor = new THREE.Color(0x0c0e11);
  const geometries: { geo: THREE.BufferGeometry; wall: boolean }[] = [
    { geo: treadGeo, wall: false },
    { geo: wallL, wall: true },
    { geo: wallR, wall: true },
  ];
  geometries.forEach(({ geo }) => geo.setAttribute("color", new THREE.BufferAttribute(new Float32Array(geo.attributes.position.count * 3), 3)));
  const recolor = () => {
    for (const { geo, wall } of geometries) {
      const pos = geo.attributes.position, col = geo.attributes.color as THREE.BufferAttribute;
      for (let i = 0; i < pos.count; i++) {
        const y = pos.getY(i);
        const u = Math.max(-1, Math.min(1, (innerSign * y) / (W / 2)));
        const [h, s, l] = heatHsl(tempAt(u, shown));
        colorOf.setHSL(h / 360, s / 100, l / 100);
        if (mixAt(u, shownMix) < 1) {
          colorOf.lerp(neutralColor, 1 - mixAt(u, shownMix));
        }
        if (wall) {
          // sidewalls stay dark rubber with only a hint of the heat beneath
          colorOf.multiplyScalar(0.32);
          colorOf.lerp(wallColor, 0.45);
        }
        col.setXYZ(i, colorOf.r, colorOf.g, colorOf.b);
      }
      col.needsUpdate = true;
    }
  };
  recolor();

  const zonesOf = (t: TireTemps): [number | null, number | null, number | null] => [t.outer, t.mid, t.inner];

  return {
    group,
    setTemps(t, snap = false) {
      const next = zonesOf(t);
      goal = next;
      goalMix = next.map((value) => value == null ? 0 : 1) as [number, number, number];
      for (let i = 0; i < 3; i++) {
        if (snap || (shown[i] == null && next[i] != null)) shown[i] = next[i];
      }
      if (snap) { shownMix = [...goalMix]; recolor(); }
    },
    /** Pressure is shown as a number in the UI, so there is nothing to draw on the tire. Kept so callers need not change. */
    setPsi() {},
    setSelected(on) { sel.visible = on; },
    tick(dt, spin = 0.5) {
      spinner.rotation.y += dt * spin; // all four roll forward (clockwise seen from the car's right side)
      const k = 1 - Math.exp(-dt * 5);
      let moved = 0;
      for (let i = 0; i < 3; i++) {
        const mixDelta = goalMix[i] - shownMix[i];
        if (Math.abs(mixDelta) > 0.01) { shownMix[i] += mixDelta * k; moved++; } else shownMix[i] = goalMix[i];
        if (goal[i] == null) {
          if (shown[i] != null) { shown[i] = null; moved++; }
          continue;
        }
        if (shown[i] == null) { shown[i] = goal[i]!; moved++; continue; }
        const d = goal[i]! - shown[i]!;
        if (Math.abs(d) > 0.05) { shown[i] = shown[i]! + d * k; moved++; } else shown[i] = goal[i];
      }
      if (moved) recolor();
    },
    dispose() {
      disposables.forEach((d) => d.dispose());
    },
  };
}
