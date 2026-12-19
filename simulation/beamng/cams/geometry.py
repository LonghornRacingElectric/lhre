import math

import numpy as np

Z = np.array([0.0, 0.0, 1.0])
X = np.array([1.0, 0.0, 0.0])


def unit(v):
    v = np.asarray(v, float)
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else v


def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def fov_y_from_x(fov_x_deg, w, h):
    return math.degrees(2 * math.atan(math.tan(math.radians(fov_x_deg) / 2) * h / w))


def fov_x_from_y(fov_y_deg, w, h):
    return math.degrees(2 * math.atan(math.tan(math.radians(fov_y_deg) / 2) * w / h))


def dir_from(yaw, pitch):
    return np.array([math.cos(pitch) * math.cos(yaw), math.cos(pitch) * math.sin(yaw), math.sin(pitch)])


def camera_axes(d):
    right = np.cross(d, Z)
    right = unit(right) if np.linalg.norm(right) > 1e-9 else X
    return right, np.cross(right, d)


def rolled_up(d, roll):
    right, up0 = camera_axes(d)
    return math.cos(roll) * up0 + math.sin(roll) * right


def rot_z(v, a):
    c, s = math.cos(a), math.sin(a)
    return np.array([c * v[0] - s * v[1], s * v[0] + c * v[1], v[2]])


def smooth_damp(cur, target, vel, omega, dt):
    # Game Programming Gems 4, 1.10: the 0.48 and 0.235 terms approximate exp(-x) for a critically damped spring.
    x = omega * dt
    e = 1.0 / (1.0 + x + 0.48 * x * x + 0.235 * x * x * x)
    change = cur - target
    temp = (vel + omega * change) * dt
    return target + (change + temp) * e, (vel - omega * temp) * e


def lowpass(cur, target, tau, dt):
    return cur + (1 - math.exp(-dt / tau)) * (target - cur) if tau > 0 else target


def shake(t, seed, amp, freqs=(0.7, 1.3, 2.9, 4.1)):
    rng = np.random.default_rng(seed)
    ph = rng.uniform(0, 2 * math.pi, len(freqs))
    w = rng.uniform(0.6, 1.0, len(freqs)) / np.arange(1, len(freqs) + 1)
    return amp * float(np.sum(w * np.sin(2 * math.pi * np.array(freqs) * t + ph)) / np.sum(w))


def pinhole(pos, d, points):
    right, up = camera_axes(d)
    out = []
    for p in points:
        q = np.asarray(p, float) - pos
        z = q @ d
        if z > 0:
            out.append((float(z), float(q @ right / z), float(q @ up / z)))
        else:
            out.append((float(z), math.nan, math.nan))
    return out


def image_shift_x(a, b):
    fa, fb = np.fft.fft2(a), np.fft.fft2(b)
    r = fa * np.conj(fb)
    c = np.fft.ifft2(r / (np.abs(r) + 1e-9)).real
    _, dx = np.unravel_index(np.argmax(c), c.shape)
    w = a.shape[1]
    return int(dx - w if dx > w / 2 else dx)


def fov_from_shift(shift_px, yaw_deg, w, h):
    f_px = abs(shift_px) / math.tan(math.radians(yaw_deg))
    if f_px <= 0:
        return None, None
    return math.degrees(2 * math.atan(w / 2 / f_px)), math.degrees(2 * math.atan(h / 2 / f_px))
