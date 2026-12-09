/* Small 3D vector, 3x3 matrix and quaternion helpers for the GG pipeline. No dependencies, so the physics can be tested on its own.

   Vehicle frame used everywhere in lib/driveday/gg:
     X forward, Y left, Z up (right-handed). Positive yaw is counter-clockwise seen from above (rotation about +Z).
   A Mat3 is row-major: rows are the output axes, so `mulMat(R, v)` turns a sensor-frame vector into a vehicle-frame one when the rows of R
   are the vehicle axes written in sensor coordinates. */

export type Vec3 = [number, number, number];
export type Mat3 = [Vec3, Vec3, Vec3];
/** Unit quaternion [w, x, y, z]. */
export type Quat = [number, number, number, number];

export const ZERO: Vec3 = [0, 0, 0];
export const IDENTITY: Mat3 = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
export const IDENTITY_QUAT: Quat = [1, 0, 0, 0];

export const add = (a: Vec3, b: Vec3): Vec3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
export const sub = (a: Vec3, b: Vec3): Vec3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
export const scale = (a: Vec3, k: number): Vec3 => [a[0] * k, a[1] * k, a[2] * k];
export const dot = (a: Vec3, b: Vec3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export const cross = (a: Vec3, b: Vec3): Vec3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
export const norm = (a: Vec3): number => Math.hypot(a[0], a[1], a[2]);
export function unit(a: Vec3): Vec3 | null {
  const n = norm(a);
  return n > 1e-12 && Number.isFinite(n) ? scale(a, 1 / n) : null;
}
export const finite3 = (a: Vec3): boolean => Number.isFinite(a[0]) && Number.isFinite(a[1]) && Number.isFinite(a[2]);

export const mulMat = (m: Mat3, v: Vec3): Vec3 => [dot(m[0], v), dot(m[1], v), dot(m[2], v)];
export const transpose = (m: Mat3): Mat3 => [[m[0][0], m[1][0], m[2][0]], [m[0][1], m[1][1], m[2][1]], [m[0][2], m[1][2], m[2][2]]];
export function matMul(a: Mat3, b: Mat3): Mat3 {
  const bt = transpose(b);
  return [0, 1, 2].map((i) => [0, 1, 2].map((j) => dot(a[i], bt[j]))) as Mat3;
}

/** Rotation matrix of a unit quaternion (active rotation: v' = R v). */
export function matFromQuat(q: Quat): Mat3 {
  const n = Math.hypot(q[0], q[1], q[2], q[3]) || 1;
  const [w, x, y, z] = [q[0] / n, q[1] / n, q[2] / n, q[3] / n];
  return [
    [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
    [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
    [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
  ];
}

export function quatFromMat(m: Mat3): Quat {
  const tr = m[0][0] + m[1][1] + m[2][2];
  let q: Quat;
  if (tr > 0) {
    const s = Math.sqrt(tr + 1) * 2;
    q = [s / 4, (m[2][1] - m[1][2]) / s, (m[0][2] - m[2][0]) / s, (m[1][0] - m[0][1]) / s];
  } else if (m[0][0] > m[1][1] && m[0][0] > m[2][2]) {
    const s = Math.sqrt(1 + m[0][0] - m[1][1] - m[2][2]) * 2;
    q = [(m[2][1] - m[1][2]) / s, s / 4, (m[0][1] + m[1][0]) / s, (m[0][2] + m[2][0]) / s];
  } else if (m[1][1] > m[2][2]) {
    const s = Math.sqrt(1 + m[1][1] - m[0][0] - m[2][2]) * 2;
    q = [(m[0][2] - m[2][0]) / s, (m[0][1] + m[1][0]) / s, s / 4, (m[1][2] + m[2][1]) / s];
  } else {
    const s = Math.sqrt(1 + m[2][2] - m[0][0] - m[1][1]) * 2;
    q = [(m[1][0] - m[0][1]) / s, (m[0][2] + m[2][0]) / s, (m[1][2] + m[2][1]) / s, s / 4];
  }
  const n = Math.hypot(...q) || 1;
  return [q[0] / n, q[1] / n, q[2] / n, q[3] / n];
}

/** Rotation by `angle` radians about a unit axis. */
export function quatFromAxisAngle(axis: Vec3, angle: number): Quat {
  const a = unit(axis) ?? [0, 0, 1];
  const s = Math.sin(angle / 2);
  return [Math.cos(angle / 2), a[0] * s, a[1] * s, a[2] * s];
}

/** Elementary rotations about X, Y, Z. */
export const rotX = (a: number): Mat3 => [[1, 0, 0], [0, Math.cos(a), -Math.sin(a)], [0, Math.sin(a), Math.cos(a)]];
export const rotY = (a: number): Mat3 => [[Math.cos(a), 0, Math.sin(a)], [0, 1, 0], [-Math.sin(a), 0, Math.cos(a)]];
export const rotZ = (a: number): Mat3 => [[Math.cos(a), -Math.sin(a), 0], [Math.sin(a), Math.cos(a), 0], [0, 0, 1]];

/** Rows are the vehicle axes written in sensor coordinates, so the result maps sensor vectors to vehicle vectors.
    `up` and `forward` are given in the sensor frame; forward is made perpendicular to up. Returns null if they are parallel. */
export function mountFromAxes(up: Vec3, forward: Vec3): Mat3 | null {
  const z = unit(up);
  if (!z) return null;
  const x = unit(sub(forward, scale(z, dot(forward, z))));
  if (!x) return null;
  const y = cross(z, x); // right-handed: Y = Z x X, pointing left
  return [x, y, z];
}

/** Is this a proper rotation (orthonormal, determinant +1)? */
export function isRotation(m: Mat3, tol = 1e-6): boolean {
  const p = matMul(m, transpose(m));
  for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) if (Math.abs(p[i][j] - (i === j ? 1 : 0)) > tol) return false;
  const det = dot(m[0], cross(m[1], m[2]));
  return Math.abs(det - 1) < tol;
}
