import json
from pathlib import Path

import numpy as np

from beamng.media.sound import dsp, garage
from beamng.media.sound.dsp import SR, db

WHEEL_R = 0.2045
FINAL_DRIVE = 3.31
SPROCKET_T = 13
POLE_PAIRS = 10
# Assumed: the CM200DZ switching frequency on Orion is not in the repo.
PWM_HZ = 12000.0
TORQUE_CURVE = ((0, 210), (2400, 210), (3000, 192), (4000, 152), (5000, 124), (6000, 103), (6200, 0))
ORDER13_DBFS = -31.6
CHAIN_ORDERS = ((13, 0.0), (26, -9.5), (39, -13.3))
HISS_OVER_ORDER13_DB = 7.0
PUMPS_UNDER_WHINE_DB = 7.0
HISS_SHAPE_DB = ((2250, -20.5), (2750, -4.0), (3250, 0.0), (3750, -2.1), (4250, -6.4), (4750, -12.8),
                 (5250, -10.7), (5750, -12.0), (6250, -15.3), (6750, -16.0), (7250, -18.9), (7750, -24.3),
                 (8250, -33.9))
ELEC_ORDERS = ((2 * POLE_PAIRS, -22.0), (6 * POLE_PAIRS, -24.0), (12 * POLE_PAIRS, -30.0))
PWM_DB = -30.0
AIR_TOP_DBFS = -24.0
ROLL_TOP_DBFS = -31.0
SCRUB_DBFS = -31.0
SQUEAL_DBFS = -38.0
V_TOP = 19.5
HISS_MIX_DB = -10.0
PUMPS_MIX_DB = -6.0
GLOBAL_GAIN_DB = 6.0
COLUMNS = ("t_s", "wheelspeed_mps", "speed_mps", "throttle", "rear_slip", "beta_deg", "ay_mps2")


def load(csv):
    d = np.genfromtxt(csv, delimiter=",", names=True)
    missing = [c for c in COLUMNS if c not in (d.dtype.names or ())]
    if missing:
        raise ValueError(f"{csv}: the log has no column {', '.join(missing)}")
    return d


def motor_torque(rpm, throttle):
    r, tq = np.array(TORQUE_CURVE, float).T
    return np.clip(throttle, 0, 1) * np.interp(rpm, r, tq)


def motor_rpm(wheelspeed_mps):
    return wheelspeed_mps / WHEEL_R * 60 / (2 * np.pi) * FINAL_DRIVE


def synth(d, seed=1, t_end=None):
    t_log = d["t_s"]
    t_end = t_end or t_log[-1]
    n = int(t_end * SR)
    t = np.arange(n) / SR

    def c(k, hz=20):
        return dsp.control(t_log, d[k], t, smooth_hz=hz)

    ws = np.clip(c("wheelspeed_mps", 15), 0, None)
    v = np.clip(c("speed_mps", 15), 0, None)
    thr = np.clip(c("throttle", 12), 0, 1)
    slip = np.abs(c("rear_slip", 15))
    beta = np.abs(c("beta_deg", 15))
    ay = np.abs(c("ay_mps2", 10))
    rpm = motor_rpm(ws)
    torque = motor_torque(rpm, thr)
    load = torque / 210.0
    rev = rpm / 60
    ph = 2 * np.pi * np.cumsum(rev) / SR
    rng = np.random.default_rng(seed)
    stems = {}

    # Whine: the chain orders get louder and brighter with load (chain tension) and a little with speed.
    fade_in = dsp.smoothstep(rpm, 150, 600)
    a13 = db(ORDER13_DBFS) * np.sqrt(2) * fade_in * (0.55 + 0.45 * load) * np.clip(rpm / 1500, 0.4, 1.6) ** 0.4
    runout = 1 + 0.15 * np.sin(ph + 0.3) + 0.06 * np.sin(ph / FINAL_DRIVE)
    w = np.zeros(n)
    for k, g in CHAIN_ORDERS:
        bright = db(3 * load) if k > 13 else 1.0
        w += db(g) * bright * np.sin(k * ph + k) * (k * rev < 20000)
    w *= a13 * runout
    el = np.zeros(n)
    for k, g in ELEC_ORDERS:
        el += db(g) * np.sin(k * ph + 0.7 * k) * (k * rev < 20000)
    fe = POLE_PAIRS * rev
    pph = 2 * np.pi * PWM_HZ * t
    pwm = db(PWM_DB) * (np.sin(pph - 2 * 2 * np.pi * np.cumsum(fe) / SR) + np.sin(pph + 2 * 2 * np.pi * np.cumsum(fe) / SR)
                        + db(-6) * np.sin(pph)) * (rpm > 30)
    el_amp = db(ORDER13_DBFS) * np.sqrt(2) * (0.1 + 0.9 * load) * fade_in
    stems["whine"] = dsp.stereo(w + el_amp * el + db(ORDER13_DBFS) * np.sqrt(2) * load * pwm, 0.1, seed)

    hiss_n = dsp.shaped_noise(n, HISS_SHAPE_DB, seed + 1)
    h = np.where(torque > 5, 1 - np.exp(-(torque - 5) / 30), 0)
    floor = db(-5.2) ** 2 * fade_in
    hp = floor + (1 - floor) * h
    stems["hiss"] = dsp.stereo(db(ORDER13_DBFS + HISS_OVER_ORDER13_DB + HISS_MIX_DB) * np.sqrt(hp) * hiss_n * fade_in,
                               0.5, seed + 2)

    # The car is in DRIVE before the take starts, so the pumps are at full speed from sample 0.
    pm = garage.pumps(n + 8 * SR, 0.0, seed + 3)[8 * SR:]
    stems["pumps"] = dsp.stereo(db(ORDER13_DBFS - PUMPS_UNDER_WHINE_DB + PUMPS_MIX_DB) * pm, 0.3, seed + 4)

    vn = v / V_TOP
    roar_lo = dsp.shaped_noise(n, [(40, -8), (110, 0), (300, -2), (800, -10), (2000, -22), (6000, -40)], seed + 5)
    roar_hi = dsp.shaped_noise(n, [(150, -14), (500, -4), (1100, 0), (2500, -8), (6000, -24)], seed + 6)
    roll = db(ROLL_TOP_DBFS) * (vn ** 1.4 * roar_lo * 0.8 + vn ** 2.0 * roar_hi * 0.6)
    s_rear = np.maximum(dsp.smoothstep(slip, 0.06, 0.55), dsp.smoothstep(beta, 4, 16)) * dsp.smoothstep(v, 0.5, 3)
    s_front = dsp.smoothstep(ay, 11.5, 16.5) * 0.45
    if "front_slip" in d.dtype.names:
        s_front = np.maximum(s_front, 0.7 * dsp.smoothstep(np.abs(c("front_slip", 15)), 0.05, 0.35)
                             * dsp.smoothstep(v, 1, 4))
    grain = 1 + 0.35 * dsp.filt(rng.standard_normal(n), "lp", 45) * 30
    scrub_curve = [(200, -14), (600, -4), (1300, 0), (2600, -4), (5000, -16), (10000, -38)]
    rasp = dsp.shaped_noise(n, scrub_curve, seed + 7)
    rasp_f = dsp.shaped_noise(n, scrub_curve, seed + 8)
    scrub = db(SCRUB_DBFS) * np.sqrt(np.clip(vn, 0.2, 1)) * (s_rear * rasp * np.clip(grain, 0, 3) + s_front * rasp_f)
    sq_on = dsp.smoothstep(np.maximum(slip, beta / 30), 0.32, 0.75) * dsp.smoothstep(v, 3, 7)
    fq = 1250 + 300 * np.clip(slip, 0, 1) + 60 * dsp.filt(rng.standard_normal(n), "lp", 8) * 25
    sq_ph = 2 * np.pi * np.cumsum(fq) / SR + np.cumsum(rng.standard_normal(n)) * 0.02
    sq = np.sin(sq_ph) + db(-9) * np.sin(1.93 * sq_ph + 1)
    squeal = (db(SQUEAL_DBFS) * np.sqrt(2) * sq_on * sq
              * np.clip(1 + 0.4 * dsp.filt(rng.standard_normal(n), "lp", 12) * 25, 0, 2))
    stems["tyres"] = dsp.stereo(roll + scrub + squeal, 0.4, seed + 9)

    body = dsp.shaped_noise(n, [(25, -6), (70, 0), (250, -5), (900, -14), (3000, -24), (9000, -38)], seed + 10)
    edge = dsp.shaped_noise(n, [(400, -12), (1500, -4), (4000, 0), (9000, -10), (16000, -24)], seed + 11)
    buffet = np.clip(1 + 0.25 * dsp.filt(rng.standard_normal(n), "lp", 3) * 90, 0.4, 1.8)
    stems["air"] = dsp.stereo(db(AIR_TOP_DBFS) * (vn ** 2 * body * buffet + 0.35 * vn ** 3 * edge), 0.8, seed + 12)

    stems = {k: dsp.fade(x, 0.02, 0.05) for k, x in stems.items()}
    total = sum(stems.values())
    g = db(GLOBAL_GAIN_DB)
    if np.abs(total).max() * g > db(-1.0):
        g = db(-1.0) / np.abs(total).max()
    ctrl = {"rpm_max": float(rpm.max()), "order13_hz_max": float(13 * rev.max()), "elec_hz_max": float(fe.max()),
            "torque_max": float(torque.max()), "global_gain_db": float(20 * np.log10(g))}
    return {k: x * g for k, x in stems.items()}, ctrl


def cmd_drive(args, stdout):
    d = load(args.log)
    stems, ctrl = synth(d)
    od = Path(args.out) / (args.name or Path(args.log).stem)
    meta = {"csv": str(Path(args.log).resolve()), "time_base": "take time t_s, sample 0 = 0.0 s", "control": ctrl,
            "stems": []}
    for k, x in stems.items():
        dsp.write_wav(od / f"{k}.wav", x)
        meta["stems"].append(dsp.report(k, x))
        stdout.write(f"{meta['stems'][-1]}\n")
    onboard = sum(stems.values())
    meta["stems"].append(dsp.report("sum_onboard", onboard))
    stdout.write(f"{meta['stems'][-1]} {ctrl}\n")
    if args.plot:
        i0, i1 = int(args.plot[0] * SR), int(args.plot[1] * SR)
        dsp.spectrogram_png(od / "stems_sheet.png", [(f"{k}", x[i0:i1], args.plot[0]) for k, x in stems.items()]
                            + [("sum (onboard)", onboard[i0:i1], args.plot[0])], title=f"{od.name} stems, take time")
    (od / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return 0
