import json
import re

import numpy as np
import pytest

from beamng.generator import build as b
from beamng.generator import sound as S
from beamng.paths import BEAMNG

LUA = BEAMNG / "lua" / "vehicle" / "controller" / "lhr_orion" / "sound.lua"


def spectrum(x, rate):
    return np.fft.rfftfreq(len(x), 1 / rate), np.abs(np.fft.rfft(x)) ** 2


def wrap_is_smooth(x):
    # The step from the last sample back to the first is no bigger than the steps inside the loop.
    return abs(x[0] - x[-1]) <= np.abs(np.diff(x)).max()


def test_whine_has_the_measured_orders_on_whole_cycles():
    x = S.whine_samples()
    f, p = spectrum(x, S.SYNTH_RATE)
    rev = S.WHINE_RPM / 60
    level = {}
    for order, _ in S.WHINE_ORDERS:
        i = int(np.argmin(abs(f - order * rev)))
        # Every part has a whole number of cycles in the loop, so each order sits on one bin with no leakage.
        assert f[i] == pytest.approx(order * rev, abs=1e-9)
        level[order] = 10 * np.log10(p[i])
    for order, db in S.WHINE_ORDERS:
        assert level[order] - level[13] == pytest.approx(db, abs=0.1)
    assert np.sqrt(np.mean(x ** 2)) == pytest.approx(S.LOOP_RMS)
    assert wrap_is_smooth(x)


def test_whine_has_nothing_but_the_orders_and_their_runout_sidebands():
    x = S.whine_samples()
    f, p = spectrum(x, S.SYNTH_RATE)
    rev = S.WHINE_RPM / 60
    allowed = {round(o * rev + d * rev, 6) for o, _ in S.WHINE_ORDERS for d in (-1, 0, 1)}
    loud = f[p > 1e-9 * p.max()]
    assert {round(v, 6) for v in loud} <= allowed


def test_hiss_follows_the_measured_band_shape():
    x = S.hiss_samples()
    f, p = spectrum(x, S.SYNTH_RATE)
    assert p[f < 2000].sum() < 1e-6 * p.sum()
    centres, db = np.array(S.HISS_SHAPE_DB).T
    # The shape is in amplitude per bin. Over 200 Hz round each inner point the power follows it to within 2 dB.
    top = None
    for c, d in zip(centres[1:-1], db[1:-1], strict=True):
        band = 10 * np.log10(p[(f >= c - 100) & (f < c + 100)].mean())
        top = band - d if top is None else top
        assert band - d == pytest.approx(top, abs=2.0), c
    assert wrap_is_smooth(x)


def test_hiss_is_the_same_on_every_build():
    assert np.array_equal(S.hiss_samples(), S.hiss_samples())


def test_pump_loop_file_is_small_mono_and_loops():
    x, rate = S.read_wav(S.PUMP_SOURCE.read_bytes())
    assert rate == S.PUMP_RATE
    assert len(x) / rate == pytest.approx(S.PUMP_LOOP_S)
    assert S.PUMP_SOURCE.stat().st_size < 100_000
    assert wrap_is_smooth(x)
    f, p = spectrum(x, rate)
    # The pump series on 914 Hz carries most of the power.
    series = sum(p[(f > h * 914 * 0.98) & (f < h * 914 * 1.02)].sum() for h in range(1, 8))
    assert series > 0.5 * p.sum()
    assert p[f < 380].sum() < 1e-3 * p.sum()


def test_derive_pump_loop_keeps_lines_and_drops_noise_and_rumble():
    rate = 48000
    t = np.arange(int(4.0 * rate)) / rate
    tones = sum(a * np.sin(2 * np.pi * h * 911.3 * t + h) for h, a in ((1, 0.02), (3, 0.03), (4, 0.015)))
    noise = 0.01 * np.random.default_rng(1).standard_normal(len(t))
    rumble = 0.2 * np.sin(2 * np.pi * 60 * t)
    clip = (0.5, 2.5)
    loop = S.derive_pump_loop(tones + noise + rumble, rate, clip_s=clip)
    ref = S.derive_pump_loop(tones, rate, clip_s=clip)
    assert len(loop) == round(S.PUMP_LOOP_S * S.PUMP_RATE)
    assert np.corrcoef(loop, ref)[0, 1] > 0.95
    assert wrap_is_smooth(loop)
    with pytest.raises(ValueError, match="shorter"):
        S.derive_pump_loop(tones, rate, clip_s=(0.5, 1.0))


def test_volumes_carry_the_measured_levels():
    v = S.volumes()
    assert max(v.values()) == pytest.approx(S.MAX_VOLUME)
    for key, db in S.LEVEL_DB.items():
        assert 20 * np.log10(v[key] / v["whine"]) == pytest.approx(db - S.LEVEL_DB["whine"])
    # The game amplifies above a volume of 1, linearly to at least 16 (measured in BeamNG.drive 0.38).
    assert all(0 < x <= 16 for x in v.values())


@pytest.fixture(scope="module")
def model():
    return b.build(with_meshes=False)


def test_sound_part_is_in_the_mod_with_its_slot_and_files(model):
    files = model.files
    part = json.loads(files[f"vehicles/lhr_orion/{S.PART}.jbeam"])[S.PART]
    assert part["slotType"] == S.PART
    assert part["controller"][1] == [S.CONTROLLER, {"name": S.PART}]
    main = json.loads(files["vehicles/lhr_orion/lhr_orion.jbeam"])["lhr_orion"]
    assert [S.PART, S.PART, "Drivetrain sound"] in main["slots"]
    for key, path in S.FILES.items():
        assert part[S.PART][f"{key}File"] == path
        x, _ = S.read_wav(files[path])
        assert np.sqrt(np.mean(x ** 2)) == pytest.approx(S.LOOP_RMS, rel=0.01)
    assert files[S.FILES["pumps"]] == S.PUMP_SOURCE.read_bytes()
    assert f"lua/vehicle/controller/{S.CONTROLLER}.lua" in files


def test_lua_reads_only_keys_that_the_generator_writes():
    lua = LUA.read_text(encoding="utf-8")
    used = set(re.findall(r"cfg\.(\w+)", lua)) | {k + "File" for k in re.findall(r'"(\w+)"', "".join(
        re.findall(r"ipairs\(\{([^}]*)\}\)", lua)))}
    assert used <= set(S.config())
    # The part stands in for the stock motor sound.
    assert "engineVolumeCoef = 0" in lua


def test_hiss_reads_the_drive_torque_without_the_motor_friction():
    # A parked motor jitters by about 1 rad/s, and its friction flips sign with it. On outputTorque1 alone, the 6 N m
    # friction of the r14 build was over the 5 N m hiss threshold, and the parked car hissed. The controller must add
    # the friction back as electricMotor.lua (BeamNG.tech 0.40.6) takes it off without a clutch: at lastOutputAV1,
    # with its static and dynamic parts, capped at |av| * inertia * 2000.
    lua = LUA.read_text(encoding="utf-8")
    assert "local torque = math.abs(driveTorque(motor))" in lua
    assert "motor.outputTorque1" not in lua
    body = re.search(r"local function driveTorque\(m\)\n(.*?)\nend\n", lua, re.S).group(1)
    assert "local av = m.lastOutputAV1 or 0" in body
    assert "math.abs((m.friction or 0) * avSign + (m.dynamicFriction or 0) * av)" in body
    assert "return torque + math.min(friction, math.abs(av) * (m.inertia or 0) * 2000) * avSign" in body
    # With a clutch, outputTorque1 is the clutch torque and holds no motor friction.
    assert "if m.clutchChild then\n    return torque\n  end" in body


def test_hiss_rises_by_the_measured_band_step_while_rolling():
    # The clip's 2.5 to 5.5 kHz band is 5.2 dB higher at 100 to 200 N m than when coasting.
    cfg = S.config()
    assert 10 * np.log10(1 / cfg["hissFloor"]) == pytest.approx(5.2, abs=0.05)
