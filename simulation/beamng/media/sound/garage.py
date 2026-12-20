import json
from pathlib import Path

import numpy as np

from beamng.media.sound import dsp
from beamng.media.sound.dsp import SR, db

# Firmware timing after LV on, in s: boot, the TS switch and precharge, PARK, the RTD press, the buzzer.
BOOT_S, PRECHARGE_S, PARK_S, RTD_S, BUZZER_S = 8.0, 8.3, 13.3, 13.6, 1.2
# DUI buzzer: TIM3 toggles a pin, 144 MHz / 145 / 501 / 2.
BUZZER_HZ = 144e6 / 145 / 501 / 2
BUZZER_HARM_DB = (0.0, -29.8, -14.3, -21.6, -17.2, -12.5, -21.1, -29.5, -28.1, -37.2, -45.0)
PUMP_DELAY_S, PUMP_TAU_S = 1.4, 0.65
PUMP_LINES = ((523.5, -8.5), (777.0, -7.3), (915.3, -7.0), (1047.0, -6.8), (1830.6, -5.4), (2745.9, -2.6),
              (3661.2, -6.2), (4576.5, -12.0), (5491.8, -15.0), (6407.1, -18.0))
ROOM = (16.0, 13.0, 6.6)
CAR = (8.0, 6.5, 0.7)
CAM = ((5.6, 4.6, 1.2), (5.6, 4.42, 1.2))
RT60 = {63: 1.9, 125: 1.8, 250: 1.7, 500: 1.6, 1000: 1.45, 2000: 1.25, 4000: 0.95, 8000: 0.65, 16000: 0.35}
LEVEL = {
    "buzzer_rms": -15.0, "buzzer_wet": -9.0,
    "air_plus": -7.0, "air_minus": -9.0, "precharge_relay": -22.0, "lv_relay": -18.0, "switch": -25.0,
    "rtd_button": -27.0, "fan_rms": -50.0, "room_rms": -62.0, "pumps_rms": -38.0,
    "door_rms": -21.0, "events_wet": -10.0,
}


def lv_relay(seed=1):
    a = dsp.modal_hit([(2850, 0, 0.007), (4630, -4, 0.005), (7900, -9, 0.003), (1120, -9, 0.012),
                       (430, -15, 0.02)], 0.09, seed=seed, noise_ms=0.8, noise_db=-8)
    b = dsp.modal_hit([(3020, 0, 0.004), (5100, -6, 0.003)], 0.03, seed=seed + 1)
    return dsp.place(a, 0.25 * b, 0.0021)


def toggle_switch(seed=2):
    a = dsp.modal_hit([(3600, 0, 0.004), (6100, -5, 0.003), (930, -8, 0.01), (1700, -6, 0.006)], 0.06,
                      seed=seed, noise_ms=0.5, noise_db=-6)
    b = dsp.modal_hit([(3300, 0, 0.003), (5600, -4, 0.002), (980, -10, 0.008)], 0.04, seed=seed + 5)
    return dsp.place(a.copy(), 0.6 * b, 0.009)


def push_button(seed=3):
    return dsp.modal_hit([(2400, 0, 0.004), (4100, -6, 0.003), (760, -6, 0.012)], 0.05, seed=seed, noise_ms=0.4)


def contactor(big=True, seed=4):
    s = 1.0 if big else 1.12
    modes = [(85 * s, -9, 0.06), (142 * s, -5, 0.045), (262 * s, -2, 0.032), (612 * s, 0, 0.022),
             (1350 * s, -4, 0.013), (2900 * s, -8, 0.007), (5200 * s, -13, 0.004)]
    a = dsp.modal_hit(modes, 0.25, seed=seed, noise_ms=1.5, noise_band=(800, 7000), noise_db=-6)
    bounce = dsp.modal_hit(modes[3:], 0.08, seed=seed + 9, noise_ms=0.6, noise_db=-8)
    a = dsp.place(a, 0.3 * bounce, 0.0037)
    return a / np.abs(a).max()


def buzzer(seconds=BUZZER_S):
    n = int((seconds + 0.06) * SR)
    t = np.arange(n) / SR
    y = np.zeros(n)
    for k, g in enumerate(BUZZER_HARM_DB, start=1):
        if k * BUZZER_HZ < 20000:
            y += db(g) * np.sin(2 * np.pi * k * BUZZER_HZ * t + (0 if k % 2 else np.pi / 2))
    env = 1 - np.exp(-t / 0.003)
    off = t > seconds
    env[off] *= np.exp(-(t[off] - seconds) / 0.012)
    y *= env
    return y / np.sqrt(np.mean(y[: int(seconds * SR)] ** 2))


def lv_fan(n, t_on, seed=11):
    t = np.arange(n) / SR
    s = np.where(t > t_on, 1 - np.exp(-(t - t_on) / 0.9), 0.0)
    rev = 3300 / 60 * s
    ph = 2 * np.pi * np.cumsum(rev) / SR
    rng = np.random.default_rng(seed)
    am = 1 + 0.08 * dsp.filt(rng.standard_normal(n), "lp", 3) * 30
    tone = (np.sin(7 * ph) + db(-9) * np.sin(14 * ph + 1) + db(-16) * np.sin(21 * ph + 2)) * am
    air = dsp.shaped_noise(n, [(200, -18), (900, -4), (1800, 0), (4000, -6), (9000, -20)], seed)
    y = s ** 2.5 * (0.55 * tone / np.sqrt(0.5) + 0.8 * air)
    full = t > t_on + 4
    return y / (np.sqrt(np.mean(y[full] ** 2)) + 1e-12) if full.any() else y


def pumps(n, t_start, seed=12):
    t = np.arange(n) / SR
    s = np.where(t > t_start, 1 - np.exp(-(t - t_start) / PUMP_TAU_S), 0.0)
    rng = np.random.default_rng(seed)
    y = np.zeros(n)
    for f, g in PUMP_LINES:
        wander = 1 + 0.002 * dsp.filt(rng.standard_normal(n), "lp", 0.4) * 60
        ph = 2 * np.pi * np.cumsum(f * s * wander) / SR
        am = 1 + 0.05 * dsp.filt(rng.standard_normal(n), "lp", 2) * 40
        y += db(g) * am * np.sin(ph + rng.uniform(0, 2 * np.pi))
    flow = dsp.shaped_noise(n, [(150, -20), (500, -6), (1200, 0), (3000, -8), (8000, -30)], seed + 1)
    y = s ** 2 * (y / 1.6 + db(-14) * flow)
    full = t > t_start + 3
    return y / (np.sqrt(np.mean(y[full] ** 2)) + 1e-12) if full.any() else y


def room_tone(n, seed=13):
    bed = dsp.shaped_noise(n, [(25, -12), (60, 0), (250, -4), (1000, -12), (4000, -24), (12000, -40)], seed)
    t = np.arange(n) / SR
    hum = np.sin(2 * np.pi * 120 * t) + db(-8) * np.sin(2 * np.pi * 240 * t + 1) + db(-14) * np.sin(2 * np.pi * 360 * t)
    y = bed + db(-14) * hum
    return y / np.sqrt(np.mean(y ** 2))


def outdoor_air(n, seed=14):
    rng = np.random.default_rng(seed)
    gust = 1 + 0.35 * dsp.filt(rng.standard_normal(n), "lp", 0.25) * 90
    y = dsp.shaped_noise(n, [(30, -10), (120, 0), (600, -5), (2500, -16), (8000, -32)], seed) * np.clip(gust, 0.3, 2)
    return y / np.sqrt(np.mean(y ** 2))


def roller_door(rise_s=3.0, height_m=3.0, seed=21):
    pre, post = 0.25, 0.8
    n = int((pre + rise_s + post) * SR)
    t = np.arange(n) / SR - pre
    rng = np.random.default_rng(seed)
    ramp = 0.3
    v = dsp.smoothstep(t, 0, ramp) * (1 - dsp.smoothstep(t, rise_s - ramp, rise_s))
    v /= np.sum(v) / SR / height_m
    vmax = v.max()
    motor_on = (t > -0.12) & (t < rise_s + 0.05)
    spin = dsp.one_pole(motor_on.astype(float), 0.06)
    rot = 1725 / 60 * spin
    ph = 2 * np.pi * np.cumsum(rot) / SR
    hum = (np.sin(2 * np.pi * 120 * t) + db(-6) * np.sin(2 * np.pi * 240 * t + 0.5)
           + db(-12) * np.sin(2 * np.pi * 360 * t + 1.1) + db(-18) * np.sin(2 * np.pi * 480 * t))
    whine = db(-10) * np.sin(28 * ph) + db(-18) * np.sin(56 * ph)
    gear = dsp.shaped_noise(n, [(300, -12), (900, 0), (2000, -6), (5000, -24)], seed) * db(-14)
    motor = spin * (hum * 0.6 + whine + gear * (v / vmax))
    pos = np.cumsum(v) / SR
    slat_idx = np.floor(pos / 0.076)
    clack_t = t[1:][np.diff(slat_idx) > 0]
    modes = [(310, -6, 0.05), (523, -3, 0.045), (847, 0, 0.035), (1290, -2, 0.025), (1870, -5, 0.02),
             (2650, -8, 0.012), (3600, -10, 0.008), (4800, -14, 0.005)]
    pool = []
    for k in range(16):
        jit = [(f * rng.uniform(0.94, 1.06), g + rng.uniform(-3, 3), d * rng.uniform(0.8, 1.2)) for f, g, d in modes]
        pool.append(dsp.modal_hit(jit, 0.12, seed=seed + 100 + k, noise_ms=0.8, noise_db=-10))
    slats = np.zeros(n)
    for tc in clack_t:
        dsp.place(slats, pool[rng.integers(16)], tc + pre + rng.normal(0, 0.003), rng.uniform(0.55, 1.0))
    rate = 45 * v / vmax
    hits = rng.random(n) < rate / SR
    rattle = np.zeros(n)
    for i in np.flatnonzero(hits):
        dsp.place(rattle, pool[rng.integers(16)][: int(0.05 * SR)], i / SR, rng.uniform(0.1, 0.4))
    rumble = dsp.shaped_noise(n, [(40, -6), (90, 0), (250, -3), (700, -14), (2000, -30)], seed + 2)
    rumble *= (v / vmax) * (1 + 0.5 * np.sin(2 * np.pi * pos / 0.076))
    y = 0.35 * motor + 0.55 * slats + 0.5 * rattle + 0.45 * rumble
    jolt = dsp.modal_hit([(70, -3, 0.08), (130, 0, 0.06), (310, -6, 0.04), (847, -10, 0.03)], 0.3, seed=seed + 3,
                         noise_ms=2, noise_db=-12)
    stop = dsp.modal_hit([(95, -2, 0.09), (180, 0, 0.07), (523, -6, 0.05), (1290, -10, 0.03), (2650, -16, 0.01)],
                         0.4, seed=seed + 4, noise_ms=2, noise_db=-10)
    brake = lv_relay(seed + 5)
    dsp.place(y, 0.5 * brake, pre - 0.12)
    dsp.place(y, 1.1 * jolt, pre + 0.02)
    dsp.place(y, 1.3 * stop, pre + rise_s - 0.02)
    dsp.place(y, 0.45 * brake, pre + rise_s + 0.09)
    return y / np.abs(y).max(), pre


def garage_ir():
    return dsp.room_ir(ROOM, CAR, CAM, RT60, beta=0.87, max_order=8, er_ms=90)


def exterior_ir(seed=31):
    n = int(1.0 * SR)
    t = np.arange(n) / SR
    rng = np.random.default_rng(seed)
    out = []
    for e in range(2):
        h = np.zeros(n)
        taps = [(0.0006 + 0.0001 * e, 0.6)] + [(rng.uniform(0.035, 0.16), rng.uniform(0.08, 0.2)) for _ in range(7)]
        for d, g in taps:
            dsp.place(h, np.array([g]), d)
        tail = rng.standard_normal(n) * np.exp(-6.91 * t / 0.55) * dsp.smoothstep(t, 0.02, 0.09) * 0.03
        tail = dsp.filt(tail, "lp", 3500)
        out.append(h + tail)
    ir = np.stack(out, 1)
    return ir / np.sqrt(np.sum(ir ** 2) / 2)


def load_times(log_path):
    log = json.loads(Path(log_path).read_text(encoding="utf-8"))
    tl = log["timeline"]
    ev = {e["event"]: e["t"] for e in log.get("events", [])}
    lv = ev.get("lv_on", tl["T_LV"])
    rtd = ev.get("rtd", lv + RTD_S)
    ext = dict((s, (a, b)) for s, a, b in tl["main"]).get("ext", (tl["T_DOOR"] - 0.2, tl["T_END"]))[0]
    return {
        "lv": lv, "boot_done": lv + BOOT_S, "ts_switch": lv + PRECHARGE_S - 0.12, "precharge": lv + PRECHARGE_S,
        "park": lv + PARK_S, "rtd_button": rtd - 0.04, "rtd": rtd, "pumps": rtd + PUMP_DELAY_S,
        "door": tl["T_DOOR"], "door_s": tl.get("door_s", 3.0), "ext_cut": ext, "end": tl["T_END"],
        "main": tl["main"],
    }


def event_list(T):
    return [
        (T["lv"] - 0.05, db(LEVEL["switch"]) * toggle_switch(2), "lv_switch"),
        (T["lv"], db(LEVEL["lv_relay"]) * lv_relay(1), "lv_relay"),
        (T["ts_switch"], db(LEVEL["switch"]) * toggle_switch(7), "ts_switch"),
        (T["precharge"], db(LEVEL["air_minus"]) * contactor(False, 4), "air_minus"),
        (T["precharge"] + 0.035, db(LEVEL["precharge_relay"]) * lv_relay(41), "precharge_relay"),
        (T["park"], db(LEVEL["air_plus"]) * contactor(True, 5), "air_plus"),
        (T["park"] + 0.06, db(LEVEL["precharge_relay"] - 3) * lv_relay(43), "precharge_relay_open"),
        (T["rtd_button"], db(LEVEL["rtd_button"]) * push_button(3), "rtd_button"),
        (T["rtd"], db(LEVEL["buzzer_rms"]) * buzzer(), "buzzer"),
    ]


def build(times, tail_s=1.5):
    T = times
    n = int((T["end"] + tail_s) * SR)
    t = np.arange(n) / SR
    g_ir, x_ir = garage_ir(), exterior_ir()

    ev = np.zeros(n)
    bz_only = np.zeros(n)
    for te, clip, name in event_list(T):
        dsp.place(bz_only if name == "buzzer" else ev, clip, te)
    ev_dry = ev + bz_only
    ev_wet = dsp.reverb(ev_dry, g_ir)
    # The buzzer is long and the room rings at its pitch, so it gets more room than the clicks.
    wet_extra = dsp.reverb(bz_only, g_ir) * (db(LEVEL["buzzer_wet"]) - db(LEVEL["events_wet"]))
    events = dsp.stereo(ev_dry, 0.0) + db(LEVEL["events_wet"]) * ev_wet + wet_extra

    room = db(LEVEL["room_rms"]) * dsp.stereo(room_tone(n), 0.6, seed=3)
    fan = db(LEVEL["fan_rms"]) * lv_fan(n, T["lv"] + 0.05)
    pmp = db(LEVEL["pumps_rms"]) * pumps(n, T["pumps"])
    car_bed = fan + pmp
    beds_int = room + dsp.stereo(car_bed, 0.15, seed=4) + db(-14) * dsp.reverb(car_bed, g_ir)

    door_m, pre = roller_door(T["door_s"])
    door = np.zeros(n)
    dsp.place(door, db(LEVEL["door_rms"]) * door_m / np.sqrt(np.mean(door_m ** 2)), T["door"] - pre)
    door_st = dsp.stereo(door, 0.2, seed=5) + db(-8) * dsp.reverb(door, x_ir) + db(-16) * dsp.reverb(door, g_ir)

    view = (t >= T["ext_cut"]).astype(float)
    open_frac = np.clip((t - T["door"]) / T["door_s"], 0, 1)
    g_open = open_frac[:, None]

    def outside(x):
        shut = dsp.filt(x, "lp", 450, order=2) * db(-22)
        through = dsp.filt(x, "lp", 6000) * db(-9)
        return shut * (1 - g_open) + through * g_open

    air = db(LEVEL["room_rms"] + 4) * dsp.stereo(outdoor_air(n), 0.7, seed=6)
    v = view[:, None]
    ev_out = events * (1 - v) + outside(events) * v
    beds_out = beds_int * (1 - v) + (outside(beds_int - room) + air) * v
    door_out = door_st * v + dsp.filt(door_st, "lp", 1200) * db(-6) * (1 - v)
    return {"events": ev_out, "beds": beds_out, "door": door_out}, view


def cut_main(x, main, xfade_s=0.03):
    segs = []
    k = int(xfade_s * SR)
    merged = []
    for _, a, b in main:
        if merged and abs(merged[-1][1] - a) < 1e-6:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    for i, (a, b) in enumerate(merged):
        handle = k if i + 1 < len(merged) else 0
        segs.append(x[int(round(a * SR)): int(round(b * SR)) + handle])
    out = segs[0]
    for s in segs[1:]:
        w = np.sin(0.5 * np.pi * np.arange(k) / k)[:, None]
        head = out[: len(out) - k]
        mid = out[len(out) - k:] * np.cos(0.5 * np.pi * np.arange(k) / k)[:, None] + s[:k] * w
        out = np.concatenate([head, mid, s[k:]])
    return out, merged


def excerpt(x, t0, t1):
    i0, i1 = int(t0 * SR), int(t1 * SR)
    y = x[max(i0, 0): i1]
    if i0 < 0:
        y = np.concatenate([np.zeros((-i0, *x.shape[1:])), y])
    return y


def cmd_garage(args, stdout):
    out = Path(args.out)
    gdir = out / "garage"
    times = load_times(args.log)
    stems, _ = build(times)
    full = sum(stems.values())
    meta = {"log": str(args.log), "times": {k: v for k, v in times.items() if k != "main"}, "stems": []}
    for k, v in stems.items():
        dsp.write_wav(gdir / f"garage_{k}.wav", v)
        meta["stems"].append(dsp.report(f"garage_{k}", v))
    dsp.write_wav(gdir / "garage_full.wav", full)
    meta["stems"].append(dsp.report("garage_full", full))
    mc, spans = cut_main(full, times["main"])
    dsp.write_wav(gdir / "garage_maincut.wav", mc)
    # The same cut as stems of their own, for the cut commands: shots cut from the main edit run on this time.
    dsp.write_wav(out / "garage_main" / "garage_maincut.wav", mc)
    meta["maincut_spans"] = spans
    meta["stems"].append(dsp.report("garage_maincut", mc))
    t0, t1 = times["lv"] - 2.0, times["end"] + 1.5
    demo = excerpt(full, t0, t1)
    dsp.write_wav(out / "garage_wakeup_demo.wav", demo)
    meta["demo"] = {"file": str(out / "garage_wakeup_demo.wav"), "garage_t0": t0, "lv_at": 2.0}
    meta["stems"].append(dsp.report("garage_wakeup_demo", demo))

    od = gdir / "oneshots"
    shots = {"lv_relay": lv_relay(1), "toggle_switch": toggle_switch(2), "contactor_air_minus": contactor(False, 4),
             "contactor_air_plus": contactor(True, 5), "precharge_relay": lv_relay(41), "rtd_button": push_button(3)}
    for k, v in shots.items():
        dsp.write_wav(od / f"{k}.wav", 0.89 * v)
    bz = buzzer()
    dsp.write_wav(od / "rtd_buzzer_dry.wav", 0.5 * bz / np.abs(bz).max())
    g_ir = garage_ir()
    bz_pad = np.concatenate([bz, np.zeros(int(2.0 * SR))]) * 0.5 / np.abs(bz).max()
    bz_room = dsp.stereo(bz_pad) + db(-6) * dsp.reverb(bz_pad, g_ir)
    dsp.write_wav(od / "rtd_buzzer_room.wav", 0.89 * bz_room / np.abs(bz_room).max())
    door_m, pre = roller_door(times["door_s"])
    door_st = dsp.stereo(door_m, 0.2, seed=5) + db(-8) * dsp.reverb(door_m, exterior_ir())
    dsp.write_wav(od / "roller_door_exterior.wav", 0.89 * door_st / np.abs(door_st).max())
    meta["oneshots"] = {"roller_door_exterior.wav": f"door starts to move {pre} s into the file",
                        "rtd_buzzer_room.wav": "buzzer starts at 0, 1.2 s, then the room tail"}
    dsp.write_wav(gdir / "ir_garage.wav", 0.5 * g_ir / np.abs(g_ir).max())
    xi = exterior_ir()
    dsp.write_wav(gdir / "ir_exterior.wav", 0.5 * xi / np.abs(xi).max())

    ev = [(times[k], k) for k in ("lv", "precharge", "park", "rtd", "pumps", "door")]
    dsp.spectrogram_png(gdir / "garage_sheet.png",
                        [("garage_full (take timeline)", full, 0.0), ("events", stems["events"], 0.0),
                         ("beds (room, fan, pumps; outdoor air after the ext cut)", stems["beds"], 0.0),
                         ("door", stems["door"], 0.0)],
                        title="Garage wake-up, garage game time", events=ev)
    (gdir / "garage_meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    for s in meta["stems"]:
        stdout.write(f"{s}\n")
    return 0
