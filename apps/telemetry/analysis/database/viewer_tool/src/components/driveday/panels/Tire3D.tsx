"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { Html, OrbitControls } from "@react-three/drei";
import { buildTire, faceCenter, outerSide, treadPoint } from "@/lib/driveday/tire3d";
import Car, { CAR_X, CAR_Z } from "./CarModel";
import { CORNERS, delta, heatHsl, type Corner, type Corners, type TireReading } from "@/lib/driveday/tires";

const ACCENT: Record<Corner, string> = { FL: "#3fb0f5", FR: "#ff9a3d", RL: "#2dd4bf", RR: "#ff6b9d" };
const ZONES = [
  { key: "outer", label: "Outer", u: -0.67 },
  { key: "mid", label: "Mid", u: 0 },
  { key: "inner", label: "Inner", u: 0.67 },
] as const;

/** Only draw while the tire is on screen: four WebGL scenes should not all burn the GPU when scrolled away. */
function useInView(ref: React.RefObject<HTMLElement | null>) {
  const [seen, setSeen] = useState(true);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver(([e]) => setSeen(e.isIntersecting), { threshold: 0.01 });
    io.observe(el);
    return () => io.disconnect();
  }, [ref]);
  return seen;
}

/** The browser can drop a WebGL context (too many open at once, a GPU reset, a long idle). The canvas then goes blank, so the scene is rebuilt as soon as that happens. */
function useContextRecovery() {
  const [key, setKey] = useState(0);
  const onCreated = ({ gl }: { gl: THREE.WebGLRenderer }) => {
    const c = gl.domElement;
    let timer: ReturnType<typeof setTimeout> | undefined;
    c.addEventListener("webglcontextlost", (e) => { e.preventDefault(); timer = setTimeout(() => setKey((k) => k + 1), 400); });
    c.addEventListener("webglcontextrestored", () => { if (timer) clearTimeout(timer); setKey((k) => k + 1); });
  };
  return { key, onCreated };
}

/** A fixed container for the labels. Without it, drei follows the canvas event target, which react-three-fiber 9.8 and later sets just after the first draw. The label then mounts twice on one element, and React drops it. */
function useLabelPortal() {
  const gl = useThree((s) => s.gl);
  return useMemo(() => ({ current: gl.domElement.parentElement as HTMLElement }), [gl]);
}

function Wheel({ corner, reading, other }: { corner: Corner; reading: TireReading; other: TireReading }) {
  const rig = useMemo(() => buildTire(corner, ACCENT[corner]), [corner]);
  useEffect(() => () => rig.dispose(), [rig]);
  const first = useRef(true);
  useEffect(() => {
    rig.setTemps(reading.temp, first.current); // the first draw snaps; later changes ease in
    rig.setPsi(reading.psi);
    first.current = false;
  }, [rig, reading]);
  useFrame((_, dt) => rig.tick(Math.min(dt, 0.05), 0.4));
  const face = faceCenter(corner);
  const portal = useLabelPortal();
  return (
    <group position={[0, 1, 0]}>
      <primitive object={rig.group} />
      {/* each third of the tread carries its own reading, and how far it moved since the other state */}
      {ZONES.map((z) => {
        const p = treadPoint(corner, z.u);
        return (
          <group key={z.key} position={p}>
            <mesh><sphereGeometry args={[0.035, 12, 12]} /><meshBasicMaterial color="#ffffff" /></mesh>
          </group>
        );
      })}
      <Html portal={portal} position={face} center distanceFactor={7} style={{ pointerEvents: "none" }} zIndexRange={[20, 0]}>
        <div className="tire3d-hub" style={{ borderColor: ACCENT[corner] }}>
          <b>{reading.psi == null ? "—" : reading.psi.toFixed(1)}</b><small>psi</small>
        </div>
      </Html>
    </group>
  );
}

/* ---------- whole car: four tires on a simple car, click one to select it ---------- */
const POS: Record<Corner, [number, number, number]> = { FL: [-CAR_X, 1, -CAR_Z], FR: [CAR_X, 1, -CAR_Z], RL: [-CAR_X, 1, CAR_Z], RR: [CAR_X, 1, CAR_Z] };

function CarWheel({ corner, reading, selected, onSelect }: { corner: Corner; reading: TireReading; selected: boolean; onSelect: (c: Corner) => void }) {
  const rig = useMemo(() => buildTire(corner, ACCENT[corner]), [corner]);
  useEffect(() => () => rig.dispose(), [rig]);
  const first = useRef(true);
  useEffect(() => {
    rig.setTemps(reading.temp, first.current);
    rig.setPsi(reading.psi);
    first.current = false;
  }, [rig, reading]);
  useEffect(() => rig.setSelected(selected), [rig, selected]);
  useFrame((_, dt) => rig.tick(Math.min(dt, 0.05), 0.5));
  const portal = useLabelPortal();
  return (
    <group position={POS[corner]}>
      <group
        onClick={(e) => { if (e.delta > 5) return; e.stopPropagation(); onSelect(corner); }}
        onPointerOver={(e) => { e.stopPropagation(); document.body.style.cursor = "pointer"; }}
        onPointerOut={() => { document.body.style.cursor = ""; }}
      >
        <primitive object={rig.group} />
      </group>
      <Html portal={portal} position={[0, 1.55, 0]} center distanceFactor={11} zIndexRange={[20, 0]} style={{ pointerEvents: "none" }}>
        <div className={"tire3d-tag" + (selected ? " on" : "")} style={{ borderColor: ACCENT[corner] }}>
          <b style={{ color: ACCENT[corner] }}>{corner}</b>
          <span>{reading.psi == null ? "—" : reading.psi.toFixed(1)}<i>psi</i></span>
        </div>
      </Html>
    </group>
  );
}

const HOME_POS = new THREE.Vector3(12.5, 7, 14.5);
const HOME_TARGET = new THREE.Vector3(0, 1.4, 0);

/** Flies the camera in to the selected tire (or back out to the whole car), then hands control back to the user. */
function FlyTo({ selected, spin, homeRequest, onUserMove }: { selected: Corner | null; spin: boolean; homeRequest: number; onUserMove: () => void }) {
  const controls = useThree((s) => s.controls) as unknown as { target: THREE.Vector3; update: () => void; addEventListener: (t: string, f: () => void) => void; removeEventListener: (t: string, f: () => void) => void } | null;
  const camera = useThree((s) => s.camera);
  const goal = useRef({ pos: HOME_POS.clone(), target: HOME_TARGET.clone() });
  const flying = useRef(false);
  const interacting = useRef(false);
  // The latest stop-spin callback, read at the end of a gesture, so a parent re-render never swaps the listeners mid-drag.
  const userMove = useRef(onUserMove);
  userMove.current = onUserMove;
  useEffect(() => {
    if (selected) {
      const [x, y, z] = POS[selected];
      const side = outerSide(selected);
      const wheel = new THREE.Vector3(x, y, z);
      const pos = new THREE.Vector3(x + side * 3.6, y + 0.9, z + 2.6);
      // shift the look-at point so the tire sits left of centre, clear of the stats panel
      const dir = wheel.clone().sub(pos).normalize();
      const right = new THREE.Vector3().crossVectors(dir, new THREE.Vector3(0, 1, 0)).normalize();
      goal.current = { pos, target: wheel.clone().addScaledVector(right, 0.95) };
    } else goal.current = { pos: HOME_POS.clone(), target: HOME_TARGET.clone() };
    flying.current = true;
  }, [selected, homeRequest]);
  useEffect(() => {
    if (!controls) return;
    // A click (on a tire or on empty space) must not stop the turntable; only a real drag, pan or zoom does.
    const from = new THREE.Vector3();
    const targetFrom = new THREE.Vector3();
    const start = () => { flying.current = false; interacting.current = true; from.copy(camera.position); targetFrom.copy(controls.target); };
    const end = () => {
      interacting.current = false;
      if (camera.position.distanceTo(from) > 0.05 || controls.target.distanceTo(targetFrom) > 0.05) userMove.current();
    };
    controls.addEventListener("start", start);
    controls.addEventListener("end", end);
    return () => { controls.removeEventListener("start", start); controls.removeEventListener("end", end); };
  }, [controls, camera]);
  useFrame((_, dt) => {
    if (!controls) return;
    if (!flying.current) {
      // slow turntable: swing the camera around the car's vertical axis (one place does all the camera moving, so nothing fights)
      if (spin && !selected && !interacting.current) {
        const t = controls.target, p = camera.position;
        const a = Math.min(dt, 0.05) * 0.35, c = Math.cos(a), s = Math.sin(a);
        const x = p.x - t.x, z = p.z - t.z;
        p.x = t.x + x * c - z * s;
        p.z = t.z + x * s + z * c;
        controls.update();
      }
      return;
    }
    const k = 1 - Math.exp(-Math.min(dt, 0.05) * 4.5);
    camera.position.lerp(goal.current.pos, k);
    controls.target.lerp(goal.current.target, k);
    controls.update();
    if (camera.position.distanceTo(goal.current.pos) < 0.03 && controls.target.distanceTo(goal.current.target) < 0.03) flying.current = false;
  });
  return null;
}

/** A simple car, slowly turning, with all four tires. Click a tire and the camera flies in; the stats panel (children) sits over the right side. */
export function CarStage({ reading, selected, onSelect, sample = false, children }: { reading: Corners<TireReading>; selected: Corner | null; onSelect: (c: Corner | null) => void; sample?: boolean; children?: React.ReactNode }) {
  const wrap = useRef<HTMLDivElement>(null);
  const visible = useInView(wrap);
  const gl3 = useContextRecovery();
  const ctl = useRef<React.ComponentRef<typeof OrbitControls>>(null);
  const [spin, setSpin] = useState(true);
  const [full, setFull] = useState(false);
  const [homeRequest, setHomeRequest] = useState(0);
  useEffect(() => {
    const sync = () => setFull(document.fullscreenElement === wrap.current);
    document.addEventListener("fullscreenchange", sync);
    return () => document.removeEventListener("fullscreenchange", sync);
  }, []);
  useEffect(() => {
    if (!full) return;
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape" && !document.fullscreenElement) setFull(false); };
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [full]);
  const toggleFull = () => {
    const el = wrap.current;
    if (!el) return;
    if (document.fullscreenElement) { void document.exitFullscreen(); return; }
    if (full) { setFull(false); return; } // fallback mode: leave the page-covering view
    if (el.requestFullscreen) el.requestFullscreen().catch(() => setFull(true));
    else setFull(true);
  };
  return (
    <div ref={wrap} className={"tire3d-stage car" + (full ? " is-full" : "")} onWheel={(e) => e.stopPropagation()} style={{ touchAction: "none" }}>
      <Canvas key={gl3.key} onCreated={gl3.onCreated} frameloop={visible ? "always" : "never"} camera={{ position: [12.5, 7, 14.5], fov: 34 }} dpr={[1, 2]} gl={{ alpha: true, antialias: true }} onPointerMissed={() => onSelect(null)}>
        <hemisphereLight args={["#cfe3ff", "#20242a", 1.0]} />
        <directionalLight position={[6, 9, 5]} intensity={2.2} />
        <directionalLight position={[-6, 3, -5]} intensity={0.8} color="#88aaff" />
        <mesh rotation-x={-Math.PI / 2} position-y={0.001}><circleGeometry args={[10, 72]} /><meshBasicMaterial color="#8a949f" transparent opacity={0.12} /></mesh>
        <FitView base={34} />
        <FlyTo selected={selected} spin={spin} homeRequest={homeRequest} onUserMove={() => setSpin(false)} />
        <Car />
        {CORNERS.map((c) => <CarWheel key={c} corner={c} reading={reading[c]} selected={selected === c} onSelect={onSelect} />)}
        <OrbitControls ref={ctl} makeDefault enablePan minDistance={2.5} maxDistance={34} maxPolarAngle={Math.PI * 0.495} target={[0, 1.4, 0]} />
      </Canvas>
      {sample ? <span className="tire-badge tire3d-sample-badge" title="These are sample tire readings.">Sample data</span> : null}
      <div className="tire3d-tools">
        <button type="button" onClick={() => { onSelect(null); setHomeRequest((n) => n + 1); setSpin(true); }}>Whole car</button>
        <button type="button" disabled={!!selected} title={selected ? "Go back to the whole car to spin it" : undefined} onClick={() => setSpin((s) => !s)}>{spin && !selected ? "Stop spin" : "Spin"}</button>
        <button type="button" onClick={toggleFull} title={full ? "Exit full screen (Esc)" : "Full screen"}>{full ? "Exit full screen" : "Full screen"}</button>
        <span>click a tire</span>
      </div>
      {children}
    </div>
  );
}

/** Keep the tire in frame at any stage shape: widen the vertical field of view when the stage is narrow, and re-read the size every frame so a resized pane never stretches the picture. */
function FitView({ base = 34 }: { base?: number }) {
  useFrame(({ camera, size, gl }) => {
    const cam = camera as import("three").PerspectiveCamera;
    const aspect = size.width / Math.max(1, size.height);
    const fov = aspect >= 1.15 ? base : Math.min(75, base * (1.15 / aspect));
    if (cam.aspect !== aspect || cam.fov !== fov) {
      cam.aspect = aspect;
      cam.fov = fov;
      cam.updateProjectionMatrix();
    }
    const c = gl.domElement;
    if (c.width === 0 || c.height === 0) return;
  });
  return null;
}

/** One tire, big, with its readings pinned to it. Drag to rotate, scroll to zoom. */
export function TireStage({ corner, reading, other }: { corner: Corner; reading: TireReading; other: TireReading }) {
  const wrap = useRef<HTMLDivElement>(null);
  const visible = useInView(wrap);
  const gl3 = useContextRecovery();
  const side = outerSide(corner);
  const ctl = useRef<React.ComponentRef<typeof OrbitControls>>(null);
  const [spin, setSpin] = useState(true);
  return (
    <div ref={wrap} className="tire3d-stage" onWheel={(e) => e.stopPropagation()} style={{ touchAction: "none" }}>
      <div className="tire3d-zones" aria-label="Tread temperature, outer to inner">
        {ZONES.map((z) => {
          const v = reading.temp[z.key];
          const d = delta(other.temp[z.key], v);
          const [h, s, l] = heatHsl(v);
          return (
            <div key={z.key} className="tire3d-pin">
              <small><i style={{ background: `hsl(${h} ${s}% ${l}%)` }} />{z.label}</small>
              <b>{v == null ? "—" : Math.round(v)}<i>°C</i></b>
              {d != null && <em>{d > 0 ? "+" : ""}{d.toFixed(0)}</em>}
            </div>
          );
        })}
      </div>
      <Canvas key={gl3.key} onCreated={gl3.onCreated} frameloop={visible ? "always" : "never"} camera={{ position: [side * 2.6, 2.1, 2.9], fov: 34 }} dpr={[1, 2]} gl={{ alpha: true, antialias: true }}>
        <hemisphereLight args={["#cfe3ff", "#20242a", 1.0]} />
        <directionalLight position={[4, 7, 5]} intensity={2.2} />
        <directionalLight position={[-5, 2, -4]} intensity={0.8} color="#88aaff" />
        <mesh rotation-x={-Math.PI / 2} position-y={0.001}><circleGeometry args={[1.9, 48]} /><meshBasicMaterial color="#8a949f" transparent opacity={0.14} /></mesh>
        <FitView />
        <Wheel corner={corner} reading={reading} other={other} />
        <OrbitControls ref={ctl} makeDefault enablePan enableZoom enableRotate enableDamping dampingFactor={0.12} zoomSpeed={0.9} screenSpacePanning minDistance={1.6} maxDistance={9} maxPolarAngle={Math.PI * 0.495} target={[0, 0.95, 0]} autoRotate={spin} autoRotateSpeed={0.7} onStart={() => setSpin(false)} />
      </Canvas>
      <div className="tire3d-tools">
        <button type="button" onClick={() => { ctl.current?.reset(); setSpin(false); }} title="Reset view">Reset</button>
        <button type="button" onClick={() => setSpin((s) => !s)} title="Auto-rotate">{spin ? "Stop spin" : "Spin"}</button>
        <span>drag · right-drag pan · scroll zoom</span>
      </div>
    </div>
  );
}
