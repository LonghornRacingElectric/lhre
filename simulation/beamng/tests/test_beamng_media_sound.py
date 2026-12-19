import io
import json
import math
import wave

import numpy as np
import pytest

from beamng.media.sound import cli, cut, drive, dsp, game, garage
from beamng.media.sound.dsp import SR

C = dsp.C_AIR


def tone(hz, seconds, amp=0.1, phase=0.0):
    return amp * np.sin(2 * np.pi * hz * np.arange(int(seconds * SR)) / SR + phase)


def peak_hz(x, lo, hi):
    x = np.asarray(x, float)
    if x.ndim == 2:
        x = x.mean(1)
    n = 8 * len(x)
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)), n))
    f = np.fft.rfftfreq(n, 1 / SR)
    band = np.flatnonzero((f >= lo) & (f <= hi))
    i = band[np.argmax(spec[band])]
    a, b, c = np.log(spec[i - 1:i + 2])
    return f[i] + 0.5 * (a - c) / (a - 2 * b + c) * (f[1] - f[0])


def line_db(x, hz, half_hz=3.0):
    x = np.asarray(x, float)
    if x.ndim == 2:
        x = x.mean(1)
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    f = np.fft.rfftfreq(len(x), 1 / SR)
    return 10 * np.log10(spec[abs(f - hz) <= half_hz].sum())


def band_share(x, lo, hi):
    x = np.asarray(x, float)
    if x.ndim == 2:
        x = x.mean(1)
    p = np.abs(np.fft.rfft(x)) ** 2
    f = np.fft.rfftfreq(len(x), 1 / SR)
    return p[(f >= lo) & (f <= hi)].sum() / p.sum()


def rms(x):
    return float(np.sqrt(np.mean(np.asarray(x, float) ** 2)))


def take_log(seconds=2.0, ws=10.0, throttle=0.0, rear_slip=0.0, beta=0.0, phase_at=None, top_at=None):
    t = np.arange(0.0, seconds + 1e-9, 0.01)
    v = np.full(len(t), ws) if top_at is None else ws * (1 - 0.3 * np.abs(t - top_at) / seconds)
    cols = {"t_s": t, "phase": (t >= (phase_at or 0.0)).astype(float), "x_m": ws * t, "y_m": np.zeros(len(t)),
            "speed_mps": v, "wheelspeed_mps": v,
            "throttle": np.full(len(t), throttle), "brake": np.zeros(len(t)), "rear_slip": np.full(len(t), rear_slip),
            "beta_deg": np.full(len(t), beta), "ay_mps2": np.zeros(len(t))}
    names = list(cols)
    d = np.zeros(len(t), dtype=[(k, float) for k in names])
    for k in names:
        d[k] = cols[k]
    return d


def write_log(path, d):
    np.savetxt(path, np.column_stack([d[k] for k in d.dtype.names]), delimiter=",", header=",".join(d.dtype.names),
               comments="")
    return path


# WAV and loudness


def test_wav_round_trip_at_24_bit(tmp_path):
    rng = np.random.default_rng(3)
    mono = 0.5 * np.clip(rng.standard_normal(4800), -1.7, 1.7)
    st = np.column_stack([mono, -mono[::-1]])
    for x in (mono, st):
        dsp.write_wav(tmp_path / "a.wav", x)
        y, sr = dsp.read_wav(tmp_path / "a.wav")
        assert sr == SR and y.shape == x.shape
        # The writer scales by 2^23 - 1 and the reader by 2^23, so the error is up to 1.5 steps of 2^-23.
        assert np.abs(y - x).max() <= 1.5 / 2 ** 23
    with wave.open(str(tmp_path / "a.wav"), "rb") as w:
        assert (w.getsampwidth(), w.getframerate(), w.getnchannels()) == (3, SR, 2)
    with wave.open(str(tmp_path / "b.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(np.array([16384, -16384], "<i2").tobytes())
    assert dsp.read_wav(tmp_path / "b.wav")[0].tolist() == [0.5, -0.5]


def test_write_wav_refuses_a_peak_above_minus_1_db_fs(tmp_path):
    edge = 10 ** (-1 / 20)
    dsp.write_wav(tmp_path / "ok.wav", np.array([0.0, edge, -edge]))
    with pytest.raises(ValueError, match="above -1.0 dB FS"):
        dsp.write_wav(tmp_path / "hot.wav", np.array([0.0, 0.9]))
    assert not (tmp_path / "hot.wav").exists()
    with pytest.raises(ValueError):
        dsp.write_wav(tmp_path / "hot.wav", np.array([0.0, 0.5]), headroom_db=-6.1)


def test_write_wav_takes_a_peak_scaled_to_the_headroom_and_refuses_a_louder_one(tmp_path):
    limit = 10 ** (-1 / 20)
    x = np.random.default_rng(7).normal(size=4800)
    scaled = x * (limit / np.abs(x).max())
    # The product of that scaling can land 1 ulp above the limit.
    dsp.write_wav(tmp_path / "a.wav", np.r_[scaled, np.nextafter(limit, 1.0)])
    with pytest.raises(ValueError, match="above -1.0 dB FS"):
        dsp.write_wav(tmp_path / "b.wav", np.r_[scaled, limit * 1.001])


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_write_wav_refuses_nan_and_infinite_samples(tmp_path, bad):
    with pytest.raises(ValueError, match="NaN or infinite"):
        dsp.write_wav(tmp_path / "bad.wav", np.array([[0.0, 0.25], [bad, 0.0]]))
    assert not (tmp_path / "bad.wav").exists()


def test_bs1770_meter_reads_a_1_khz_sine_at_its_known_loudness():
    # BS.1770: a 0 dB FS sine near 1 kHz in one channel reads -3.01 LUFS.
    x = tone(1000.0, 5.0, amp=10 ** (-20 / 20))
    assert dsp.loudness(x)[0] == pytest.approx(-23.01, abs=0.05)
    assert dsp.loudness(np.column_stack([x, x]))[0] == pytest.approx(-20.0, abs=0.05)
    assert dsp.loudness(np.zeros(SR))[0] == -np.inf


def test_the_relative_gate_drops_the_quiet_part():
    loud = tone(1000.0, 5.0, amp=0.1)
    quiet = tone(1000.0, 5.0, amp=0.1 * 10 ** (-30 / 20))
    # 47 blocks of 400 ms are all loud and 3 straddle the edge (0.75, 0.5, 0.25 loud). The quiet blocks are under
    # the relative gate. Without that gate the result would be about 3 LU lower.
    expected = dsp.loudness(loud)[0] + 10 * math.log10((47 + 1.5) / 50)
    assert dsp.loudness(np.r_[loud, quiet])[0] == pytest.approx(expected, abs=0.01)


def test_report_gives_loudness_peak_and_length():
    r = dsp.report("t", tone(1000.0, 2.0, amp=0.5))
    assert r["peak_dbfs"] == pytest.approx(-6.0, abs=0.1) and r["seconds"] == 2.0
    assert r["true_peak_dbtp"] >= r["peak_dbfs"] - 0.05


def test_report_gives_null_loudness_for_silence_so_the_json_stays_strict():
    r = dsp.report("air", np.zeros((SR, 2)))
    assert (r["lufs_i"], r["lufs_st_max"]) == (None, None)
    assert json.loads(json.dumps(r, allow_nan=False))["seconds"] == 1.0
    assert isinstance(dsp.report("t", tone(1000.0, 2.0, amp=0.5))["lufs_i"], float)


def test_shaped_noise_has_unit_rms_and_no_energy_outside_its_curve():
    x = dsp.shaped_noise(SR, [(1000, 0), (2000, 0)], seed=4)
    assert rms(x) == pytest.approx(1.0, abs=1e-6)
    assert band_share(x, 990, 2010) > 0.999999
    assert np.array_equal(x, dsp.shaped_noise(SR, [(1000, 0), (2000, 0)], seed=4))


def test_place_and_fade():
    bed = np.zeros(10)
    dsp.place(bed, np.ones(4), 8 / SR)
    dsp.place(bed, np.ones(4), -2 / SR)
    assert bed.tolist() == [1, 1, 0, 0, 0, 0, 0, 0, 1, 1]
    y = dsp.fade(np.ones((SR, 2)), 0.1, 0.1)
    assert y[0].tolist() == [0, 0] and y[SR // 2].tolist() == [1, 1] and y[-1, 0] < 1e-6


def test_modal_hit_rings_at_its_mode():
    x = dsp.modal_hit([(612.0, 0.0, 0.05)], 0.25, seed=1)
    assert np.abs(x).max() == pytest.approx(1.0)
    assert peak_hz(x, 200, 2000) == pytest.approx(612.0, abs=1.0)


# Drive synth


@pytest.mark.parametrize("ws", [10.0, 15.0])
def test_the_whine_sits_on_the_chain_orders_of_the_wheel_speed(ws):
    stems, ctrl = drive.synth(take_log(2.0, ws=ws))
    rev = drive.motor_rpm(ws) / 60
    x = stems["whine"][int(0.5 * SR): int(1.9 * SR)]
    assert peak_hz(x, 13 * rev * 0.9, 13 * rev * 1.1) == pytest.approx(13 * rev, abs=0.2)
    assert ctrl["order13_hz_max"] == pytest.approx(13 * rev)
    # No throttle: no load, so the orders keep their measured levels under order 13.
    l13 = line_db(x, 13 * rev)
    for order, rel_db in drive.CHAIN_ORDERS[1:]:
        assert line_db(x, order * rev) - l13 == pytest.approx(rel_db, abs=0.5)


def test_the_hiss_is_in_its_measured_band_and_air_grows_with_speed():
    stems, _ = drive.synth(take_log(2.0, ws=10.0, throttle=1.0))
    assert band_share(stems["hiss"][SR // 2:], 2000, 8500) > 0.99
    slow, _ = drive.synth(take_log(2.0, ws=5.0))
    assert rms(stems["air"][SR // 2:]) / rms(slow["air"][SR // 2:]) == pytest.approx(4.0, rel=0.25)
    rest, _ = drive.synth(take_log(2.0, ws=0.0))
    assert rms(rest["air"]) == 0.0


def test_tyre_scrub_comes_in_a_slide_in_its_band():
    grip, _ = drive.synth(take_log(2.0, ws=12.0))
    slide, _ = drive.synth(take_log(2.0, ws=12.0, rear_slip=0.5, beta=15.0))
    a, b = grip["tyres"][SR // 2:], slide["tyres"][SR // 2:]
    assert rms(b) > 2 * rms(a)
    assert band_share(b - a, 400, 4000) > 0.6


def test_the_synth_mix_never_goes_above_minus_1_db_fs():
    stems, ctrl = drive.synth(take_log(2.0, ws=19.5, throttle=1.0, rear_slip=0.6, beta=20.0))
    assert np.abs(sum(stems.values())).max() <= 10 ** (-1 / 20) + 1e-9
    assert ctrl["global_gain_db"] <= drive.GLOBAL_GAIN_DB


def test_drive_command_writes_stems_and_the_log_path(tmp_path):
    log = write_log(tmp_path / "take.csv", take_log(1.0))
    assert cli.main(["drive", str(log), "--out", str(tmp_path / "out")], stdout=io.StringIO()) == 0
    od = tmp_path / "out" / "take"
    assert sorted(p.stem for p in od.glob("*.wav")) == ["air", "hiss", "pumps", "tyres", "whine"]
    meta = json.loads((od / "meta.json").read_text(encoding="utf-8"))
    assert meta["control"]["rpm_max"] == pytest.approx(drive.motor_rpm(10.0))
    t, x, y = cut.car_track(od)
    assert t[-1] == pytest.approx(1.0) and x[-1] == pytest.approx(10.0)


def strict_json(path):
    def refuse(name):
        raise AssertionError(f"{path} has {name}, which is not JSON")
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=refuse)


def test_drive_on_a_stationary_take_writes_strict_json(tmp_path):
    log = write_log(tmp_path / "take.csv", take_log(1.0, ws=0.0))
    assert cli.main(["drive", str(log), "--out", str(tmp_path / "out")], stdout=io.StringIO()) == 0
    meta = strict_json(tmp_path / "out" / "take" / "meta.json")
    air = next(s for s in meta["stems"] if s["stem"] == "air")
    assert air["lufs_i"] is None and air["peak_dbfs"] == -240.0


def test_drive_plot_takes_a_window_shorter_than_one_spectrogram_segment(tmp_path):
    log = write_log(tmp_path / "take.csv", take_log(1.0))
    # 0.02 s is 960 samples, under the 1536-sample overlap of a full segment.
    assert cli.main(["drive", str(log), "--out", str(tmp_path / "out"), "--plot", "0,0.02"],
                    stdout=io.StringIO()) == 0
    od = tmp_path / "out" / "take"
    assert (od / "stems_sheet.png").is_file() and (od / "meta.json").is_file()


def test_drive_needs_the_beamng_columns(tmp_path):
    d = take_log(1.0)
    names = [n for n in d.dtype.names if n != "rear_slip"]
    np.savetxt(tmp_path / "x.csv", np.column_stack([d[k] for k in names]), delimiter=",", header=",".join(names),
               comments="")
    assert cli.main(["drive", str(tmp_path / "x.csv"), "--out", str(tmp_path)], stdout=io.StringIO()) == 2


# Distance and Doppler


def radial_range(r0, v):
    def rng(tt):
        return r0 - v * (tt - tt[0])
    return rng


def test_the_distance_gain_law():
    assert cut.distance_gain_db(5.0) == pytest.approx(0.0)
    assert cut.distance_gain_db(10.0) == pytest.approx(-0.6 * 20 * math.log10(2))
    assert cut.distance_gain_db(50.0) == pytest.approx(-12.0)
    assert cut.distance_gain_db(1.0) == pytest.approx(cut.distance_gain_db(2.0))


def test_the_doppler_delay_is_the_extra_range_over_c_and_zero_at_the_closest_point():
    tt = np.linspace(0.0, 4.0, 401)
    r = np.hypot(20.0 * (tt - 2.0), 12.0)
    delay = tt - cut.doppler_times(tt, r)
    assert delay[200] == 0.0
    assert delay == pytest.approx((r - 12.0) / C)
    assert delay[0] - delay[100] == pytest.approx((r[0] - r[100]) / C)


@pytest.mark.parametrize("v", [20.0, -20.0, 0.0])
def test_the_doppler_shift_of_a_tone(v):
    f0 = 1000.0
    stems = {"tone": dsp.stereo(tone(f0, 4.0, amp=0.3))}
    y, r = cut.render(stems, "trackside", 1.0, 2.0, 1.0, radial_range(80.0, v))
    measured = peak_hz(y[int(0.2 * SR):], 900, 1100)
    # The read time moves by (r - r_min) / c, so the pitch moves by 1 + v / c with the range rate -v.
    assert measured == pytest.approx(f0 * (1 + v / C), abs=0.3)
    # That is the moving-source law c / (c - v) to second order in v / c.
    assert measured / f0 == pytest.approx(C / (C - v), abs=(v / C) ** 2 + 3e-4)
    assert r[0] == 80.0


def test_views_without_doppler_keep_the_pitch_and_onboard_views_ignore_the_camera():
    stems = {"tone": dsp.stereo(tone(1000.0, 4.0, amp=0.3))}
    y, r = cut.render(stems, "chase", 1.0, 2.0, 1.0, radial_range(80.0, 20.0))
    assert peak_hz(y[int(0.2 * SR):], 900, 1100) == pytest.approx(1000.0, abs=0.3) and r is not None
    y, r = cut.render(stems, "gopro", 1.0, 2.0, 1.0, radial_range(80.0, 20.0))
    assert r is None


def test_slow_motion_lowers_the_pitch_like_tape():
    stems = {"tone": dsp.stereo(tone(1000.0, 4.0, amp=0.3))}
    y, _ = cut.render(stems, "gopro", 1.0, 2.0, 0.5)
    assert len(y) == 2 * SR
    assert peak_hz(y, 300, 700) == pytest.approx(500.0, abs=0.3)
    tt = cut.take_times(1.0, 2.0, [[0.0, 1.0], [2.0, 0.5]])
    assert tt[-1] == pytest.approx(1.0 + 1.5, abs=1e-3)


def test_speed_keyframes_in_any_order_read_the_same_take_times():
    ramp = cut.take_times(1.0, 2.0, [[0.0, 1.0], [2.0, 0.5]])
    assert np.array_equal(cut.take_times(1.0, 2.0, [[2.0, 0.5], [0.0, 1.0]]), ramp)
    assert np.array_equal(cut.take_times(1.0, 1.0, 0.5), 1.0 + 0.5 * np.arange(SR) / SR)
    with pytest.raises(ValueError, match="speed must be > 0"):
        cut.take_times(1.0, 1.0, [[0.0, 1.0], [1.0, 0.0]])


def test_views_take_the_stems_they_name():
    stems = {"game_onboard": np.ones((10, 2)), "game_ext": 2 * np.ones((10, 2)), "pumps": 4 * np.ones((10, 2))}
    assert cut.mix_view(stems, "gopro")[0].tolist() == [5.0, 5.0]
    assert cut.mix_view(stems, "wheel")[0] == pytest.approx(10 ** (-3 / 20) + 4)


def test_shot_camera_reads_points_and_paths():
    t = np.array([0.0, 1.0])
    assert cut.shot_camera({"cam_xyz": [3, 4, 9]})(t).tolist() == [[3, 4, 1.0], [3, 4, 1.0]]
    assert cut.shot_camera({"camera": {"tripod": [3, 4], "height": 2.5}})(t)[0].tolist() == [3, 4, 2.0]
    path = cut.shot_camera({"cam_path": [{"t": 0, "pos": [0, 0, 7]}, {"t": 2, "pos": [2, 4, 7]}]})
    assert path(t)[1].tolist() == [1, 2, 1.0]
    assert cut.shot_camera({"id": "x"}) is None


# Cut commands


def write_poses(path, t0, n, cam, car0, car_v):
    with path.open("w", encoding="utf-8") as f:
        for i in range(n):
            t = t0 + i / 100
            car = [car0[0] + car_v * (t - t0), car0[1], car0[2]]
            f.write(json.dumps({"i": i, "t": round(t, 4), "fov_x": 90.0, "cam": [cam, [1, 0, 0], [0, 0, 1]],
                                "car": [car, [1, 0, 0], [0, 0, 1]]}) + "\n")


def test_read_poses_gives_the_range_and_the_take_time_of_a_frame(tmp_path):
    write_poses(tmp_path / "V01.frames.jsonl", 1.0, 50, [0.0, 3.0, 4.0], [-10.0, 0.0, 0.0], 10.0)
    p = cut.read_poses(tmp_path / "V01.frames.jsonl")
    assert p["fps"] == pytest.approx(100.0)
    assert p["r"][0] == pytest.approx(math.sqrt(100 + 9 + 16))
    assert cut.pose_time(p, 10) == pytest.approx(1.1)
    assert cut.pose_time(p, 60) == pytest.approx(1.6)


def test_edl_cuts_from_frames_files_shot_plans_and_notes(tmp_path):
    import yaml
    stems = tmp_path / "stems"
    for name, hz in (("game_ext", 1000.0), ("game_onboard", 700.0)):
        dsp.write_wav(stems / f"{name}.wav", dsp.stereo(tone(hz, 6.0, amp=0.2)))
    log = write_log(tmp_path / "take.csv", take_log(6.0, ws=10.0))
    film = tmp_path / "film"
    (film / "V01").mkdir(parents=True)
    write_poses(film / "V01.frames.jsonl", 1.0, 300, [20.0, 10.0, 1.5], [0.0, 0.0, 0.5], 10.0)
    plan = {"shots": [{"id": "V02", "mode": "passby", "take_t0": 0.5, "take_t1": 3.0, "cam_xyz": [30.0, 8.0],
                       "cam_h": 1.5}]}
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    edl = {"shots": [
        {"id": "V01", "source": {"pattern": str(film / "V01" / "f_%05d.png"), "fps": 100.0, "start_number": 0},
         "in": 0.5, "dur": 1.0, "note": "trackside pass"},
        {"id": "V02", "source": {"pattern": str(film / "V02" / "f_%05d.png"), "fps": 100.0}, "in": 0.25, "dur": 1.0},
        {"id": "N01", "dur": 0.5, "note": "gopro, take 2.0"},
        {"id": "T01", "dur": 2.0, "note": "title card"},
        {"id": "B01", "beats": 4},
    ]}
    (tmp_path / "edl.yaml").write_text(yaml.safe_dump(edl), encoding="utf-8")
    out = io.StringIO()
    assert cli.main(["edl", str(tmp_path / "edl.yaml"), "--stems", str(stems), "--shots", str(tmp_path / "plan.json"),
                     "--log", str(log), "--out", str(tmp_path / "cuts")], stdout=out) == 0
    cuts = {c["id"]: c for c in json.loads((tmp_path / "cuts" / "cuts.json").read_text(encoding="utf-8"))["cuts"]}
    assert set(cuts) == {"V01", "V02", "N01"}
    assert "skip T01" in out.getvalue() and "skip B01" in out.getvalue()
    v1 = cuts["V01"]
    assert (v1["take_t_in"], v1["view"], v1["doppler"]) == (1.5, "trackside", True)
    assert v1["poses"] == str(film / "V01.frames.jsonl")
    assert v1["r_min_m"] == pytest.approx(math.sqrt(0 + 100 + 1.0), abs=0.2)
    v2 = cuts["V02"]
    assert (v2["take_t_in"], v2["view"], v2["doppler"], v2["poses"]) == (0.75, "passby", True, None)
    n1 = cuts["N01"]
    assert (n1["take_t_in"], n1["view"], n1["camera"]) == (2.0, "gopro", False)
    x, _ = dsp.read_wav(tmp_path / "cuts" / "V01.wav")
    assert len(x) == int(round(1.3 * SR))


def test_edl_reads_defaults_film_folders_and_relative_paths_like_the_edit_engine(tmp_path, monkeypatch):
    import yaml
    stems = tmp_path / "stems"
    for name, hz in (("game_ext", 1000.0), ("game_onboard", 700.0)):
        dsp.write_wav(stems / f"{name}.wav", dsp.stereo(tone(hz, 6.0, amp=0.2)))
    edl_dir = tmp_path / "edit"
    for folder, t0 in (("V05", 1.0), ("V06", 3.0)):
        (edl_dir / "film" / folder).mkdir(parents=True)
        write_poses(edl_dir / "film" / f"{folder}.frames.jsonl", t0, 200, [20.0, 10.0, 1.5], [0.0, 0.0, 0.5], 10.0)
    (tmp_path / "plan.json").write_text(json.dumps({"shots": [{"id": "V06", "mode": "track", "take_t0": 9.0}]}),
                                       encoding="utf-8")
    edl = {"defaults": {"in": 0.5, "dur": 0.5, "source": {"fps": 100.0}}, "shots": [
        {"id": "closeup", "source": {"film": "film/V05"}},
        {"id": "wide", "source": {"pattern": "film/V06/f_%05d.png"}},
        {"id": "onb", "note": "onboard, take 2.0"},
        {"id": "spin", "note": "wheelspin, take 1.0"},
        {"note": "gopro, take 1.5"},
    ]}
    (edl_dir / "edl.yaml").write_text(yaml.safe_dump(edl), encoding="utf-8")
    # The paths in the EDL are relative to its folder, not to the working folder.
    monkeypatch.chdir(tmp_path)
    assert cli.main(["edl", str(edl_dir / "edl.yaml"), "--stems", str(stems), "--shots", str(tmp_path / "plan.json"),
                     "--out", str(tmp_path / "cuts")], stdout=io.StringIO()) == 0
    cuts = {c["id"]: c for c in json.loads((tmp_path / "cuts" / "cuts.json").read_text(encoding="utf-8"))["cuts"]}
    assert set(cuts) == {"closeup", "wide", "onb", "spin", "s04"}
    assert (cuts["closeup"]["take_t_in"], cuts["closeup"]["poses"]) == (1.5, str(edl_dir / "film" / "V05.frames.jsonl"))
    assert (cuts["wide"]["take_t_in"], cuts["wide"]["view"], cuts["wide"]["doppler"]) == (3.5, "track", True)
    assert (cuts["onb"]["take_t_in"], cuts["onb"]["view"], cuts["onb"]["dur"]) == (2.0, "onboard", 0.5)
    assert (cuts["spin"]["view"], cuts["s04"]["view"]) == ("chase", "gopro")
    assert (tmp_path / "cuts" / "s04.wav").is_file()


def test_edl_takes_a_shot_source_of_another_kind_over_the_default_source(tmp_path):
    import yaml
    stems = tmp_path / "stems"
    dsp.write_wav(stems / "game_ext.wav", dsp.stereo(tone(1000.0, 6.0, amp=0.2)))
    edl_dir = tmp_path / "edit"
    for folder, t0 in (("V05", 1.0), ("V06", 3.0)):
        (edl_dir / "film" / folder).mkdir(parents=True)
        write_poses(edl_dir / "film" / f"{folder}.frames.jsonl", t0, 200, [20.0, 10.0, 1.5], [0.0, 0.0, 0.5], 10.0)
    # The editor renders the shot's image sequence, not the default film folder, so the sound must follow it.
    edl = {"defaults": {"dur": 0.5, "source": {"film": "film/V06"}},
           "shots": [{"id": "closeup", "source": {"pattern": "film/V05/f_%05d.png", "fps": 100.0}}]}
    (edl_dir / "edl.yaml").write_text(yaml.safe_dump(edl), encoding="utf-8")
    assert cli.main(["edl", str(edl_dir / "edl.yaml"), "--stems", str(stems), "--out", str(tmp_path / "cuts")],
                    stdout=io.StringIO()) == 0
    cut_row = json.loads((tmp_path / "cuts" / "cuts.json").read_text(encoding="utf-8"))["cuts"][0]
    assert cut_row["poses"] == str(edl_dir / "film" / "V05.frames.jsonl") and cut_row["take_t_in"] == 1.0


def test_edl_gives_a_freeze_shot_no_sound_bed(tmp_path):
    import yaml
    stems = tmp_path / "stems"
    dsp.write_wav(stems / "game_ext.wav", dsp.stereo(tone(1000.0, 6.0, amp=0.2)))
    edl_dir = tmp_path / "edit"
    (edl_dir / "film" / "V05").mkdir(parents=True)
    write_poses(edl_dir / "film" / "V05.frames.jsonl", 1.0, 200, [20.0, 10.0, 1.5], [0.0, 0.0, 0.5], 10.0)
    edl = {"defaults": {"dur": 0.5, "source": {"film": "film/V05"}},
           "shots": [{"id": "moving"}, {"id": "held", "freeze": 0.3}]}
    (edl_dir / "edl.yaml").write_text(yaml.safe_dump(edl), encoding="utf-8")
    out = io.StringIO()
    assert cli.main(["edl", str(edl_dir / "edl.yaml"), "--stems", str(stems), "--out", str(tmp_path / "cuts")],
                    stdout=out) == 0
    cuts = json.loads((tmp_path / "cuts" / "cuts.json").read_text(encoding="utf-8"))["cuts"]
    assert [c["id"] for c in cuts] == ["moving"] and "skip held: a freeze shot" in out.getvalue()
    assert not list((tmp_path / "cuts").glob("held*"))


def test_a_view_in_a_note_is_a_whole_word():
    assert cut.note_view("onboard, take 2.0") == "onboard"
    assert cut.note_view("trackside pass") == "trackside"
    assert cut.note_view("track, then trackside") == "track"
    assert cut.note_view("wheelspin at the exit") == "chase"
    assert cut.note_view("title card") == "chase"


@pytest.mark.parametrize("sid", ["../escape", "a/b", "a\\b", "C:x", "..", ""])
def test_a_shot_id_must_be_a_plain_file_name(sid):
    with pytest.raises(cut.CutError, match="plain file name"):
        cut.file_id(sid)


def test_edl_and_shots_refuse_a_shot_id_that_is_a_path(tmp_path, capsys):
    import yaml
    stems = tmp_path / "stems"
    dsp.write_wav(stems / "game_onboard.wav", dsp.stereo(tone(700.0, 2.0, amp=0.2)))
    (tmp_path / "edl.yaml").write_text(yaml.safe_dump({"shots": [
        {"id": "N01", "dur": 0.5, "note": "gopro, take 0.5"},
        {"id": "../escape", "dur": 0.5, "note": "gopro, take 0.5"}]}), encoding="utf-8")
    out = tmp_path / "out" / "cuts"
    assert cli.main(["edl", str(tmp_path / "edl.yaml"), "--stems", str(stems), "--out", str(out)],
                    stdout=io.StringIO()) == 2
    assert "'../escape' is not a plain file name" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
    (tmp_path / "plan.json").write_text(json.dumps([{"id": "a/b", "mode": "gopro", "take_t0": 0.0, "take_t1": 1.0}]),
                                        encoding="utf-8")
    assert cli.main(["shots", str(tmp_path / "plan.json"), "--stems", str(stems), "--out", str(out)],
                    stdout=io.StringIO()) == 2
    assert not (tmp_path / "out").exists()


def test_window_command_with_a_fixed_camera_and_the_level_command(tmp_path):
    stems = tmp_path / "stems"
    dsp.write_wav(stems / "game_ext.wav", dsp.stereo(tone(1000.0, 4.0, amp=0.2)))
    log = write_log(tmp_path / "take.csv", take_log(4.0, ws=10.0))
    out = io.StringIO()
    assert cli.main(["window", "--stems", str(stems), "--view", "trackside", "--t0", "0.5", "--t1", "3.5",
                     "--cam=20,12,1.5", "--log", str(log), "-o", str(tmp_path / "w.wav")], stdout=out) == 0
    assert "r 12.0-" in out.getvalue()
    assert cli.main(["window", "--stems", str(stems), "--t0", "0.5", "--t1", "1.5", "--cam=20,12,1.5",
                     "-o", str(tmp_path / "w.wav")], stdout=out) == 2
    assert cli.main(["level", str(stems / "game_ext.wav"), "--lufs", "-30", "-o", str(tmp_path / "l.wav")],
                    stdout=out) == 0
    assert dsp.loudness(dsp.read_wav(tmp_path / "l.wav")[0])[0] == pytest.approx(-30.0, abs=0.05)


def test_level_refuses_a_silent_recording(tmp_path, capsys):
    dsp.write_wav(tmp_path / "silent.wav", np.zeros((SR, 2)))
    assert cli.main(["level", str(tmp_path / "silent.wav"), "-o", str(tmp_path / "l.wav")], stdout=io.StringIO()) == 2
    assert "silent.wav: the recording is silent" in capsys.readouterr().err
    assert not (tmp_path / "l.wav").exists()


# Game recordings


def test_game_on_take_reads_the_recording_on_take_time(tmp_path):
    ramp = np.arange(SR, dtype=float) / SR * 0.5
    dsp.write_wav(tmp_path / "rec.wav", ramp)
    y = game.game_on_take(tmp_path / "rec.wav", 0.25, 1.0, SR // 2)
    assert y[1000, 0] == pytest.approx(ramp[1000 + SR // 4], abs=1e-6)
    y = game.game_on_take(tmp_path / "rec.wav", 0.0, 0.5, SR)
    assert y[2001, 1] == pytest.approx(0.5 * (ramp[1000] + ramp[1001]), abs=1e-6)
    assert y[0, 0] == 0.0


def test_the_exciter_adds_a_top_band_24_db_under_the_2_to_8_khz_band():
    x = dsp.stereo(dsp.shaped_noise(2 * SR, [(500, 0), (6000, 0), (7000, -40)], seed=2) * 0.1)
    added = game.excite(x) - x
    ref = rms(dsp.filt(x, "bp", (2000, 8000), order=2))
    assert 20 * math.log10(rms(added) / ref) == pytest.approx(-24.0, abs=0.01)
    assert band_share(added, 8000, 24000) > 0.95


def test_the_launch_and_the_slide_window_come_from_the_log():
    d = take_log(4.0, phase_at=1.5)
    d["beta_deg"][250] = -18.0
    d["beta_deg"][50] = 30.0
    assert game.launch_time(d) == 1.5
    assert game.slide_window(d, 1.5) == pytest.approx((2.0, 3.0))


def test_a_take_with_no_slide_after_the_launch_balances_at_the_launch():
    d = take_log(4.0, phase_at=2.0)
    d["beta_deg"][50] = 30.0
    assert game.slide_window(d, 2.0) == pytest.approx((1.5, 2.5))


def test_a_balance_window_must_hold_audio_and_a_partial_window_uses_what_it_holds():
    x = dsp.stereo(tone(1000.0, 4.0, amp=0.2))
    with pytest.raises(ValueError, match="the window 10-11 s has no audio"):
        game.window_lufs(x, 10.0, 11.0)
    with pytest.raises(ValueError, match="no audio"):
        game.window_lufs(x, -2.0, -1.0)
    assert game.window_lufs(x, -0.5, 0.5) == game.window_lufs(x, 0.0, 0.5)
    assert game.window_lufs(x, 3.5, 5.0) == game.window_lufs(x, 3.5, 4.0)


def test_game_names_a_recording_with_no_sound_after_the_launch(tmp_path, capsys):
    log = write_log(tmp_path / "take.csv", take_log(2.0, ws=12.0, phase_at=0.5))
    dsp.write_wav(tmp_path / "on.wav", dsp.stereo(tone(700.0, 3.0, amp=0.2)))
    dsp.write_wav(tmp_path / "ext.wav", np.zeros((3 * SR, 2)))
    assert cli.main(["game", "--log", str(log), "--onboard", str(tmp_path / "on.wav"), "--ext", str(tmp_path / "ext.wav"),
                     "--slide", "1:2", "--out", str(tmp_path / "out")], stdout=io.StringIO()) == 2
    assert "ext.wav: no sound to measure from the launch at 0.5 s on" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_game_command_sets_the_beds_and_balances_the_synth(tmp_path):
    log = write_log(tmp_path / "take.csv", take_log(3.0, ws=12.0, throttle=0.5, rear_slip=0.4, phase_at=0.5,
                                                    top_at=2.0))
    rng = np.random.default_rng(5)
    for name in ("on.wav", "ext.wav"):
        dsp.write_wav(tmp_path / name, dsp.stereo(0.05 * np.clip(rng.standard_normal(5 * SR), -3, 3)))
    (tmp_path / "align.json").write_text(json.dumps({"files": {"on.wav": {"offset_s": 0.5, "ratio": 1.0},
                                                               "ext.wav": {"offset_s": 0.2, "ratio": 1.0}}}),
                                         encoding="utf-8")
    assert cli.main(["game", "--log", str(log), "--onboard", str(tmp_path / "on.wav"), "--ext", str(tmp_path / "ext.wav"),
                     "--align", str(tmp_path / "align.json"), "--slide", "1:2", "--views",
                     "--out", str(tmp_path / "out")], stdout=io.StringIO()) == 0
    od = tmp_path / "out" / "take"
    meta = json.loads((od / "stems" / "take.json").read_text(encoding="utf-8"))
    assert meta["launch_s"] == 0.5 and meta["game"]["game_ext"]["offset_s"] == 0.2
    assert meta["balance_db"]["tyres_on"]["window_s"] == [1.0, 2.0]
    for s in meta["stems"]:
        if s["stem"].startswith("game_"):
            assert s["lufs_i"] == pytest.approx(game.GAME_LUFS, abs=0.1)
    beds = {k: dsp.read_wav(od / "stems" / f"{k}.wav")[0] for k in ("game_onboard", "tyres_on")}
    gap = game.window_lufs(beds["tyres_on"], 1.0, 2.0) - game.window_lufs(beds["game_onboard"], 1.0, 2.0)
    assert gap == pytest.approx(game.BALANCE["on"]["tyres"], abs=0.05)
    assert meta["balance_db"]["air_ext"]["window_s"] == [1.4, 2.6]
    assert all(np.isfinite(v["gain_db"]) for v in meta["balance_db"].values())
    assert sorted(p.stem for p in (od / "views").glob("*.wav")) == sorted(cut.GAME_VIEWS)


# Garage set


def test_the_buzzer_sounds_at_the_firmware_pitch_with_the_measured_harmonics():
    assert garage.BUZZER_HZ == 144e6 / 145 / 501 / 2
    assert garage.BUZZER_HZ == pytest.approx(991.12, abs=0.01)
    x = garage.buzzer()
    steady = x[int(0.1 * SR): int(1.1 * SR)]
    assert rms(x[: int(garage.BUZZER_S * SR)]) == pytest.approx(1.0)
    assert peak_hz(steady, 900, 1100) == pytest.approx(garage.BUZZER_HZ, abs=0.2)
    f1 = line_db(steady, garage.BUZZER_HZ)
    for k in (3, 5, 6):
        assert line_db(steady, k * garage.BUZZER_HZ) - f1 == pytest.approx(garage.BUZZER_HARM_DB[k - 1], abs=0.3)


def test_garage_times_follow_the_firmware_timing_and_the_main_cut_joins_spans(tmp_path):
    log = {"timeline": {"T_LV": 6.3, "T_DOOR": 21.5, "T_END": 26.0, "door_s": 3.0,
                        "main": [["a", 0.0, 2.0], ["b", 2.0, 4.0], ["ext", 10.0, 12.0]]},
           "events": [{"event": "lv_on", "t": 6.32}, {"event": "rtd", "t": 19.92}]}
    (tmp_path / "garage_log.json").write_text(json.dumps(log), encoding="utf-8")
    T = garage.load_times(tmp_path / "garage_log.json")
    assert T["park"] == pytest.approx(6.32 + garage.PARK_S)
    assert T["pumps"] == pytest.approx(19.92 + garage.PUMP_DELAY_S)
    assert T["ext_cut"] == 10.0
    names = [name for _, _, name in garage.event_list(T)]
    assert names[0] == "lv_switch" and names[-1] == "buzzer"
    x = np.ones((15 * SR, 2))
    out, merged = garage.cut_main(x, T["main"])
    assert merged == [[0.0, 4.0], [10.0, 12.0]]
    assert len(out) == 6 * SR


def test_the_main_cut_ends_at_the_end_of_its_last_span():
    ramp = np.repeat((np.arange(12 * SR) / (12 * SR))[:, None], 2, axis=1)
    for main in ([["a", 0.0, 2.0]], [["a", 0.0, 1.0], ["b", 1.0, 2.0]]):
        out, merged = garage.cut_main(ramp[: 3 * SR], main)
        assert merged == [[0.0, 2.0]] and len(out) == 2 * SR
        assert np.array_equal(out, ramp[: 2 * SR])
    # A last span at the end of the audio has no handle to drop.
    out, _ = garage.cut_main(ramp, [["a", 0.0, 2.0], ["b", 10.0, 12.0]])
    assert len(out) == 4 * SR and np.array_equal(out[-1], ramp[-1])


def test_an_excerpt_that_starts_before_the_take_starts_with_silence():
    x = np.repeat((1.0 + np.arange(3 * SR))[:, None], 2, axis=1)
    y = garage.excerpt(x, -1.0, 2.0)
    assert len(y) == 3 * SR and not y[:SR].any() and y[SR].tolist() == [1.0, 1.0]
    assert np.array_equal(garage.excerpt(x, 0.5, 1.0), x[SR // 2: SR])


def test_the_pumps_spin_up_after_their_start_and_settle_at_unit_rms():
    x = garage.pumps(5 * SR, 1.0)
    assert np.abs(x[: SR]).max() == 0.0
    assert rms(x[4 * SR:]) == pytest.approx(1.0, rel=0.1)


def test_a_short_room_response_has_unit_energy_per_ear():
    ir = dsp.room_ir((6.0, 5.0, 3.0), (3.0, 2.5, 1.0), ((2.0, 2.0, 1.2), (2.0, 1.8, 1.2)), {500: 0.4, 4000: 0.2},
                     max_order=2, er_ms=30.0)
    assert ir.shape == (int(1.2 * 0.4 * SR), 2)
    assert np.sum(ir ** 2, axis=0) == pytest.approx([1.0, 1.0], rel=0.2)
    assert np.sum(ir ** 2) == pytest.approx(2.0)
