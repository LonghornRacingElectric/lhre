"use client";

import { memo, useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";

/* An open-wheel Formula SAE electric racer in Longhorn Racing colours (black with burnt orange), built from simple solids, in tire-radius units (tire radius = 1, about 26 cm).
   The car faces -z. Left tires sit at -x. Real proportions: wheelbase about 1.6 m, track about 1.2 m, wings above and ahead. */
export const CAR_X = 2.35; // half track
export const CAR_Z = 3.0;  // half wheelbase
const FLOOR = 0.5;

type V3 = [number, number, number];

/** A side profile, drawn as [z, y] points and extruded sideways to `width`. Gives swoopy bodywork from a few points. */
function Profile({ pts, width, x = 0, color, rough = 0.35, metal = 0.45, bevel = 0.05, emissive }: { pts: [number, number][]; width: number; x?: number; color: string; rough?: number; metal?: number; bevel?: number; emissive?: string }) {
  const geo = useMemo(() => {
    const shape = new THREE.Shape();
    pts.forEach(([z, y], i) => (i ? shape.lineTo(z, y) : shape.moveTo(z, y)));
    shape.closePath();
    const g = new THREE.ExtrudeGeometry(shape, { depth: Math.max(0.01, width - bevel * 2), bevelEnabled: bevel > 0, bevelThickness: bevel, bevelSize: bevel, bevelSegments: 3, curveSegments: 6 });
    g.translate(0, 0, -(width - bevel * 2) / 2);
    g.rotateY(-Math.PI / 2); // shape x becomes world z, extrusion becomes world x
    g.computeVertexNormals();
    return g;
  }, [pts, width, bevel]);
  return (
    <mesh geometry={geo} position-x={x}>
      <meshStandardMaterial color={color} roughness={rough} metalness={metal} emissive={emissive ?? "#000"} emissiveIntensity={emissive ? 0.6 : 0} />
    </mesh>
  );
}

/** A thin round bar between two points: suspension arms, pushrods, roll hoop. */
function Rod({ a, b, r = 0.035, color = "#1b1f25" }: { a: V3; b: V3; r?: number; color?: string }) {
  const { pos, quat, len } = useMemo(() => {
    const A = new THREE.Vector3(...a), B = new THREE.Vector3(...b);
    const d = B.clone().sub(A);
    return { pos: A.clone().add(B).multiplyScalar(0.5), len: d.length(), quat: new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), d.normalize()) };
  }, [a, b]);
  return (
    <mesh position={pos} quaternion={quat}>
      <cylinderGeometry args={[r, r, len, 8]} />
      <meshStandardMaterial color={color} roughness={0.5} metalness={0.6} />
    </mesh>
  );
}

function Box({ p, s, color, rot, rough = 0.4, metal = 0.4, emissive }: { p: V3; s: V3; color: string; rot?: V3; rough?: number; metal?: number; emissive?: string }) {
  return (
    <mesh position={p} rotation={rot}>
      <boxGeometry args={s} />
      <meshStandardMaterial color={color} roughness={rough} metalness={metal} emissive={emissive ?? "#000"} emissiveIntensity={emissive ? 0.7 : 0} />
    </mesh>
  );
}

const BLACK = "#0e1013";
const ORANGE = "#c85a0a"; // burnt orange
const CREAM = "#f3e6d3";
const ACCENT = "#ff8a2b";

/** Text drawn to a canvas so it can sit on the car as a decal. Transparent background unless `bg` is given. */
function label(text: string, opts: { w?: number; h?: number; fg?: string; bg?: string; size?: number; spacing?: number } = {}): THREE.CanvasTexture {
  const { w = 512, h = 128, fg = CREAM, bg, size = 84, spacing = 6 } = opts;
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  const g = c.getContext("2d")!;
  if (bg) { g.fillStyle = bg; g.fillRect(0, 0, w, h); }
  g.fillStyle = fg;
  g.font = `900 ${size}px Impact, "Arial Black", system-ui, sans-serif`;
  g.textAlign = "center"; g.textBaseline = "middle";
  (g as unknown as { letterSpacing: string }).letterSpacing = spacing + "px";
  g.fillText(text, w / 2, h / 2 + 4);
  const t = new THREE.CanvasTexture(c);
  t.anisotropy = 4;
  return t;
}

/** A flat decal: a plane just off a surface. */
function Decal({ map, p, s, ry = 0 }: { map: THREE.Texture; p: V3; s: [number, number]; ry?: number }) {
  return (
    <mesh position={p} rotation-y={ry}>
      <planeGeometry args={s} />
      <meshStandardMaterial map={map} transparent roughness={0.5} metalness={0.1} polygonOffset polygonOffsetFactor={-2} />
    </mesh>
  );
}

/** A tall wing panel with its own artwork on the front (-z) and back (+z) faces. */
function Panel({ p, s, rotX = 0, front, back, color = ORANGE }: { p: V3; s: V3; rotX?: number; front?: THREE.Texture; back?: THREE.Texture; color?: string }) {
  const mats = useMemo(() => {
    const base = () => new THREE.MeshStandardMaterial({ color, roughness: 0.4, metalness: 0.35 });
    const face = (t?: THREE.Texture) => (t ? new THREE.MeshStandardMaterial({ map: t, roughness: 0.4, metalness: 0.2 }) : base());
    return [base(), base(), base(), base(), face(back), face(front)];
  }, [color, front, back]);
  return <mesh position={p} rotation-x={rotX} material={mats}><boxGeometry args={s} /></mesh>;
}

function Car() {
  const [face, setFace] = useState<THREE.Texture | null>(null);
  useEffect(() => {
    let alive = true;
    new THREE.TextureLoader().load("/driver-face.png", (t) => {
      t.colorSpace = THREE.SRGBColorSpace;
      t.anisotropy = 8;
      if (alive) setFace(t); else t.dispose();
    }, undefined, () => {});
    return () => { alive = false; };
  }, []);
  useEffect(() => () => { face?.dispose(); }, [face]);
  const art = useMemo(() => ({
    texasFront: label("TEXAS", { bg: BLACK, fg: CREAM, size: 96, spacing: 14 }),
    goFast: label("GO FAST", { bg: ORANGE, fg: CREAM, size: 92, spacing: 8 }),
    getMoney: label("GET MONEY", { bg: ORANGE, fg: CREAM, size: 92, spacing: 8 }),
    texasSide: label("TEXAS", { fg: CREAM, size: 100, spacing: 10 }),
    hundred: label("100", { w: 256, h: 128, fg: "#ffffff", size: 100, spacing: 2 }),
  }), []);
  const artMounted = useRef(false);
  useEffect(() => {
    artMounted.current = true;
    return () => {
      artMounted.current = false;
      queueMicrotask(() => {
        if (!artMounted.current) Object.values(art).forEach((texture) => texture.dispose());
      });
    };
  }, [art]);
  const nose: [number, number][] = [[-4.7, FLOOR], [-4.7, 0.95], [-4.35, 1.2], [-2.2, 1.55], [-0.2, 1.8], [-0.2, FLOOR]];
  const tub: [number, number][] = [[-0.2, FLOOR], [-0.2, 1.8], [0.0, 1.8], [0.0, FLOOR]];
  const seatBack: [number, number][] = [[0.0, FLOOR], [0.0, 1.9], [1.35, 2.05], [1.5, FLOOR]];
  const sidepod: [number, number][] = [[-0.3, FLOOR], [-0.3, 1.2], [0.5, 1.5], [2.6, 1.35], [3.2, FLOOR]];
  const power: [number, number][] = [[1.4, FLOOR], [1.45, 2.2], [2.3, 2.45], [4.3, 2.0], [4.5, FLOOR]];
  const diffuser: [number, number][] = [[3.2, FLOOR], [5.0, 1.5], [5.0, 1.62], [3.2, 0.7]];
  const swoosh: [number, number][] = [[-0.2, 0.74], [0.6, 0.98], [1.5, 1.06], [2.35, 0.92], [2.45, 0.86], [1.5, 0.94], [0.6, 0.86], [-0.2, 0.66]];
  const sides = [-1, 1] as const;

  return (
    <group>
      {/* floor, orange trim and glow */}
      <Box p={[0, FLOOR - 0.04, 0.4]} s={[2.6, 0.1, 7.4]} color={BLACK} rough={0.5} metal={0.2} />
      {sides.map((s) => <Box key={s} p={[s * 1.3, FLOOR - 0.01, 0.4]} s={[0.05, 0.05, 7.4]} color={ORANGE} />)}
      <Box p={[0, FLOOR - 0.12, 0.4]} s={[2.3, 0.02, 6.8]} color="#000" emissive={ACCENT} rough={1} metal={0} />
      <Profile pts={diffuser} width={1.9} color={BLACK} rough={0.5} metal={0.2} bevel={0.02} />

      {/* big blocky nose (rounded), seat back, sidepods, accumulator box */}
      <Profile pts={nose} width={1.7} color={BLACK} rough={0.25} metal={0.5} bevel={0.2} />
      <Profile pts={tub} width={1.3} color={BLACK} rough={0.25} metal={0.5} />
      <Profile pts={seatBack} width={1.15} color={BLACK} rough={0.25} metal={0.5} />
      <Box p={[0, 1.83, -2.2]} s={[0.16, 0.02, 3.6]} color={ORANGE} rot={[0.07, 0, 0]} />
      {sides.map((s) => (
        <group key={s}>
          <Box p={[s * 0.62, 1.45, 0.6]} s={[0.1, 0.85, 1.7]} color={BLACK} />
          <Profile pts={sidepod} width={1.0} x={s * 1.2} color={BLACK} rough={0.25} metal={0.5} />
          <Profile pts={swoosh} width={1.03} x={s * 1.2} color={ORANGE} bevel={0.01} />
          <Decal map={art.texasSide} p={[s * 1.72, 0.62, 1.55]} s={[1.5, 0.34]} ry={s * Math.PI / 2} />
          <Box p={[s * 1.2, 0.9, -0.33]} s={[0.8, 0.55, 0.08]} color="#040506" rough={0.9} metal={0.1} />
          <mesh position={[s * 1.15, 1.1, 3.2]}><cylinderGeometry args={[0.36, 0.36, 0.12, 24]} /><meshStandardMaterial color="#1b1f25" metalness={0.8} roughness={0.35} /></mesh>
          <Box p={[s * 0.85, 0.82, -4.7]} s={[0.03, 0.03, 0.02]} color={ORANGE} />
        </group>
      ))}
      <Profile pts={power} width={1.15} color={BLACK} rough={0.35} metal={0.4} />
      <Box p={[0, 0.9, 4.58]} s={[1.5, 0.12, 0.1]} color={ORANGE} />
      {sides.map((s) => <Box key={"cb" + s} p={[s * 0.7, 0.9, 4.58]} s={[0.1, 0.5, 0.1]} color={ORANGE} />)}
      {sides.map((s) => <Box key={"ne" + s} p={[s * 0.85, 0.62, -2.6]} s={[0.03, 0.04, 4.2]} color={ORANGE} />)}

      {/* cockpit: seat, driver in a helmet and race suit, steering wheel, spaceframe hoops */}
      <Box p={[0, 0.75, 0.55]} s={[0.8, 0.08, 1.3]} color="#0b0c0e" rough={0.9} metal={0.1} />
      <mesh position={[0, 1.5, 0.75]} rotation-x={0.35}><capsuleGeometry args={[0.3, 0.5, 8, 16]} /><meshStandardMaterial color="#1a1c21" roughness={0.7} /></mesh>
      <Box p={[0, 1.55, 0.5]} s={[0.5, 0.06, 0.05]} color={ORANGE} rot={[0.35, 0, 0]} />
      {sides.map((s) => <Rod key={"arm" + s} a={[s * 0.4, 1.95, 0.8]} b={[s * 0.2, 2.0, -0.45]} r={0.1} color="#1a1c21" />)}
      {/* the driver's head: orange helmet shell with his face on the front (the car faces -z) */}
      <mesh position={[0, 2.4, 0.6]}><sphereGeometry args={[0.31, 32, 32]} /><meshStandardMaterial color={ORANGE} roughness={0.25} metalness={0.4} /></mesh>
      {face ? (
        <mesh position={[0, 2.4, 0.6]}>
          <sphereGeometry args={[0.322, 40, 40, Math.PI * 1.5 - 0.95, 1.9, 0.5, 1.75]} />
          <meshStandardMaterial map={face} transparent alphaTest={0.02} roughness={0.7} metalness={0} polygonOffset polygonOffsetFactor={-2} />
        </mesh>
      ) : (
        <Box p={[0, 2.4, 0.3]} s={[0.46, 0.14, 0.12]} color="#050608" rough={0.1} metal={0.8} />
      )}
      <mesh position={[0, 2.0, -0.55]} rotation-x={-1.15}><torusGeometry args={[0.24, 0.035, 8, 24]} /><meshStandardMaterial color="#0b0c0e" roughness={0.6} /></mesh>
      {sides.map((s) => (
        <group key={s}>
          <Rod a={[s * 0.6, 1.9, 1.0]} b={[s * 0.2, 3.9, 1.3]} r={0.06} />
          <Rod a={[s * 0.6, 1.8, -0.8]} b={[s * 0.38, 2.75, -0.5]} r={0.05} />
          <Rod a={[s * 0.2, 3.9, 1.3]} b={[s * 0.5, 2.5, 2.4]} r={0.05} />
          <Rod a={[s * 0.4, 2.7, 1.1]} b={[s * 0.6, 1.9, 2.3]} r={0.04} />
          <Rod a={[s * 0.6, 1.9, 1.0]} b={[s * 0.5, 2.5, 2.4]} r={0.04} />
        </group>
      ))}
      <Rod a={[-0.2, 3.9, 1.3]} b={[0.2, 3.9, 1.3]} r={0.06} />
      <Rod a={[-0.38, 2.75, -0.5]} b={[0.38, 2.75, -0.5]} r={0.05} />
      <Rod a={[-0.55, 2.2, 1.12]} b={[0.55, 2.2, 1.12]} r={0.04} />

      {/* front wing: wide, flat, several low elements well ahead of the nose, orange leading edge */}
      <Box p={[0, 0.4, -5.7]} s={[5.5, 0.04, 0.95]} color={BLACK} rough={0.4} />
      <Box p={[0, 0.62, -5.55]} s={[5.5, 0.04, 0.55]} color={BLACK} rot={[0.3, 0, 0]} />
      <Box p={[0, 0.84, -5.45]} s={[4.2, 0.04, 0.4]} color={BLACK} rot={[0.45, 0, 0]} />
      <Box p={[0, 0.38, -6.2]} s={[5.5, 0.04, 0.06]} color={ORANGE} />
      {sides.map((s) => (
        <group key={s}>
          <Box p={[s * 2.75, 0.7, -5.65]} s={[0.06, 0.8, 1.7]} color={BLACK} />
          <Box p={[s * 2.75, 0.32, -5.65]} s={[0.065, 0.05, 1.72]} color={ORANGE} />
          <Rod a={[s * 0.3, 0.7, -4.6]} b={[s * 0.5, 0.5, -5.5]} r={0.05} />
          <Rod a={[s * 0.7, 0.7, -4.4]} b={[s * 1.2, 0.45, -5.6]} r={0.04} />
        </group>
      ))}

      {/* rear wing: wide tall panels with the team's words, big black endplates with the car number */}
      <Panel p={[0, 4.25, 5.35]} s={[4.0, 1.0, 0.07]} rotX={-0.28} front={art.texasFront} back={art.goFast} />
      <Panel p={[0, 3.25, 5.1]} s={[4.0, 1.0, 0.07]} rotX={-0.45} back={art.getMoney} />
      {sides.map((s) => (
        <group key={s}>
          <Box p={[s * 2.03, 3.65, 5.2]} s={[0.07, 2.7, 2.4]} color={BLACK} rough={0.3} />
          <Box p={[s * 2.05, 2.28, 5.2]} s={[0.075, 0.08, 2.4]} color={ORANGE} />
          <Decal map={art.hundred} p={[s * 2.085, 3.0, 5.8]} s={[0.9, 0.45]} ry={s * Math.PI / 2} />
        </group>
      ))}
      <Box p={[0, 1.6, 5.25]} s={[2.4, 0.05, 0.6]} color={BLACK} rot={[-0.1, 0, 0]} />
      <Rod a={[0, 2.2, 4.3]} b={[0, 3.1, 5.0]} r={0.07} />

      {/* suspension: upper and lower wishbones, pushrod and tie rod per corner */}
      {(["FL", "FR", "RL", "RR"] as const).map((c) => {
        const s = c.endsWith("L") ? -1 : 1;
        const z = c.startsWith("F") ? -CAR_Z : CAR_Z;
        const hub = s * (CAR_X - 0.34);
        const ch = s * 0.62;
        return (
          <group key={c}>
            <Rod a={[ch, 1.45, z - 0.45]} b={[hub, 1.4, z]} />
            <Rod a={[ch, 1.45, z + 0.45]} b={[hub, 1.4, z]} />
            <Rod a={[ch, 0.7, z - 0.45]} b={[hub, 0.55, z]} r={0.04} />
            <Rod a={[ch, 0.7, z + 0.45]} b={[hub, 0.55, z]} r={0.04} />
            <Rod a={[hub, 0.65, z]} b={[s * 0.75, 1.75, z]} r={0.03} color={ORANGE} />
            <Rod a={[ch, 1.05, z + 0.5]} b={[hub, 0.95, z + 0.2]} r={0.025} />
            <mesh position={[hub, 1, z]} rotation-z={Math.PI / 2}><cylinderGeometry args={[0.16, 0.16, 0.14, 20]} /><meshStandardMaterial color="#9aa3ad" metalness={0.8} roughness={0.35} /></mesh>
          </group>
        );
      })}
    </group>
  );
}

export default memo(Car);
