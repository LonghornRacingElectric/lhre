import io
import json
import math

import numpy as np
import pytest
from PIL import Image
from scipy.signal import butter, lfilter

from beamng.media.overlay import cli, columns, hud, telemetry
from beamng.media.overlay.columns import LogError

R_M, V_MPS, SETTLE_S = 20.0, 10.0, 1.0
LAP_S = 2 * math.pi * R_M / V_MPS
COLS = ("t_s", "phase", "lap", "x_m", "y_m", "heading_rad", "speed_mps", "throttle", "brake", "handwheel_deg",
        "beta_deg")


def circle_log(laps=2.25, lap_lag_s=0.0, beta_deg=0.0, t_end=None):
    t_end = t_end or SETTLE_S + laps * LAP_S
    t = np.arange(0.0, t_end, 0.01)
    th = np.maximum(t - SETTLE_S, 0.0) * V_MPS / R_M
    th_lag = np.maximum(t - SETTLE_S - lap_lag_s, 0.0) * V_MPS / R_M
    moving = t >= SETTLE_S
    return {
        "t_s": t, "phase": moving.astype(float), "lap": np.floor(th_lag / (2 * math.pi)),
        "x_m": R_M * np.cos(th), "y_m": R_M * np.sin(th), "heading_rad": th + math.pi / 2,
        "speed_mps": V_MPS * moving, "throttle": 0.4 * moving, "brake": np.zeros(len(t)),
        "handwheel_deg": 30.0 * moving, "beta_deg": np.full(len(t), beta_deg),
    }


def write_csv(path, d, names=None):
    names = names or list(d)
    with path.open("w", encoding="utf-8") as f:
        f.write(",".join(names) + "\n")
        for row in zip(*(d[k] for k in names), strict=True):
            f.write(",".join(f"{v:.12g}" for v in row) + "\n")
    return path


# Lap timing


def test_lap_one_starts_at_the_first_phase_row_and_the_clock_never_goes_negative():
    tel = telemetry.Telemetry(circle_log())
    assert tel.lap_start[0] == pytest.approx(SETTLE_S)
    for t in (0.0, 0.3, 0.99, SETTLE_S):
        s = tel.at(t)
        assert (s["lap"], s["lap_t"], s["last"]) == (1, 0.0, None)
    assert tel.at(SETTLE_S + 2.0)["lap_t"] == pytest.approx(2.0)


def test_a_log_without_phase_starts_lap_one_at_zero():
    d = circle_log()
    del d["phase"]
    tel = telemetry.Telemetry(d)
    assert tel.lap_start[0] == 0.0
    assert tel.at(0.5)["lap_t"] == pytest.approx(0.5)


@pytest.mark.parametrize("phase", [True, False])
def test_a_log_in_unix_seconds_reads_as_the_same_log_from_zero(phase):
    base = circle_log()
    if not phase:
        del base["phase"]
    t0 = 1.7e9
    late = dict(base, t_s=base["t_s"] + t0)
    ref, tel = telemetry.Telemetry(base), telemetry.Telemetry(late)
    assert abs(len(tel.tg) - len(ref.tg)) <= 1 and tel.tg[0] == t0
    assert tel.lap_start == pytest.approx(ref.lap_start + t0)
    for t in (0.0, 0.5, SETTLE_S + 3.0):
        a, b = ref.at(t), tel.at(t + t0)
        assert (b["lap"], b["lap_t"], b["txt_kmh"]) == (a["lap"], pytest.approx(a["lap_t"], abs=1e-5), a["txt_kmh"])
        assert b["kmh"] == pytest.approx(a["kmh"], abs=1e-6)


@pytest.mark.parametrize("lap_column", [True, False])
def test_a_log_that_never_reaches_phase_one_keeps_the_clock_at_zero(tmp_path, lap_column):
    d = circle_log()
    d["phase"] = np.zeros(len(d["t_s"]))
    if not lap_column:
        del d["lap"]
    tel = telemetry.Telemetry(d)
    assert tel.n_laps == 1
    for t in (0.0, SETTLE_S + 2.0, SETTLE_S + 1.5 * LAP_S, tel.t_end):
        s = tel.at(t)
        assert (s["lap"], s["lap_t"], s["last"]) == (1, 0.0, None)
    out = io.StringIO()
    assert cli.main(["--log", str(write_csv(tmp_path / "log.csv", d)), "laps"], stdout=out) == 0
    assert "LAP 1/1 0:00.00" in out.getvalue()


def test_a_lap_counter_change_before_the_launch_ends_no_lap():
    d = circle_log()
    d["lap"] = d["lap"] + (d["t_s"] >= 0.5)
    tel = telemetry.Telemetry(d)
    assert tel.n_laps == 3 and tel.lap_start[0] == pytest.approx(SETTLE_S)


def test_a_1_hz_log_with_10_s_laps_ends_each_lap_at_its_own_crossing():
    lap_s, go = 10.4, 2.0
    t = np.arange(0.0, 50.0, 1.0)
    th = np.maximum(t - go, 0.0) * 2 * math.pi / lap_s
    moving = t >= go
    d = {"t_s": t, "phase": moving.astype(float), "lap": np.floor(th / (2 * math.pi)),
         "x_m": R_M * np.cos(th), "y_m": R_M * np.sin(th), "heading_rad": th + math.pi / 2,
         "speed_mps": 2 * math.pi * R_M / lap_s * moving}
    tel = telemetry.Telemetry(d)
    # Each 50-row search window holds four crossings here.
    assert tel.n_laps == 5
    assert np.all(np.diff(tel.lap_start) > 0)
    assert tel.lap_start == pytest.approx(go + lap_s * np.arange(5), abs=0.05)
    assert tel.lap_time[:4] == pytest.approx(lap_s, abs=0.05)
    assert [tel.at(go + lap_s * (k + 0.5))["lap"] for k in range(5)] == [1, 2, 3, 4, 5]


def test_a_lap_ends_at_the_line_crossing_and_not_at_the_lap_counter_row():
    tel = telemetry.Telemetry(circle_log(lap_lag_s=0.2))
    assert tel.n_laps == 3
    assert tel.lap_end[:2] == pytest.approx([SETTLE_S + LAP_S, SETTLE_S + 2 * LAP_S], abs=1e-3)
    assert tel.lap_start[1:] == pytest.approx(tel.lap_end[:2])
    assert tel.lap_end[2] == pytest.approx(tel.t_end)


def test_the_last_lap_extrapolates_to_the_line_when_the_log_stops_just_short():
    short_m = 1.0
    d = circle_log(t_end=SETTLE_S + 2 * LAP_S - short_m / V_MPS + 0.005)
    tel = telemetry.Telemetry(d)
    assert tel.lap_end[-1] == pytest.approx(SETTLE_S + 2 * LAP_S, abs=2e-3)
    assert tel.lap_end[-1] > d["t_s"][-1]


def test_last_lap_shows_from_lap_two_and_takes_the_game_lap_times():
    tel = telemetry.Telemetry(circle_log())
    assert tel.at(SETTLE_S + 0.5 * LAP_S)["last"] is None
    s = tel.at(SETTLE_S + 1.5 * LAP_S)
    assert s["lap"] == 2 and s["last"] == pytest.approx(LAP_S, abs=1e-3)
    tel = telemetry.Telemetry(circle_log(), lap_times=[12.0, 12.5, 13.0])
    assert tel.at(SETTLE_S + 2.1 * LAP_S)["last"] == 12.5
    with pytest.raises(LogError, match="lap"):
        telemetry.Telemetry(circle_log(), lap_times=[12.0])


def test_a_log_without_a_lap_column_is_one_lap():
    d = circle_log()
    del d["lap"]
    tel = telemetry.Telemetry(d)
    assert tel.n_laps == 1 and tel.at(SETTLE_S + 1.5 * LAP_S)["lap_t"] == pytest.approx(1.5 * LAP_S)


def test_clock_format():
    assert telemetry.fmt_clock(0.0) == "0:00.00"
    assert telemetry.fmt_clock(42.4915) == "0:42.49"
    assert telemetry.fmt_clock(65.5) == "1:05.50"


def test_clock_format_carries_a_rounded_minute():
    assert telemetry.fmt_clock(59.994) == "0:59.99"
    assert telemetry.fmt_clock(59.999) == "1:00.00"
    assert telemetry.fmt_clock(60.0) == "1:00.00"
    assert telemetry.fmt_clock(119.996) == "2:00.00"


# Column map


def test_the_default_map_reads_the_beamng_log_and_skips_missing_optional_columns(tmp_path):
    d = circle_log()
    path = write_csv(tmp_path / "log.csv", d, [c for c in COLS if c not in ("beta_deg", "brake")])
    data = columns.read_log(path, columns.load_map())
    assert set(data) == set(COLS) - {"beta_deg", "brake"}
    assert data["x_m"] == pytest.approx(d["x_m"], abs=1e-6)
    assert telemetry.Telemetry(data).at(5.0)["beta"] == 0.0


def test_a_custom_map_brings_a_real_car_log_to_the_same_channels(tmp_path):
    d = circle_log(beta_deg=4.0)
    car = {"Time [ms]": d["t_s"] * 1000 + 5000, "East": d["x_m"], "North": d["y_m"],
           "Yaw (deg)": np.degrees(d["heading_rad"]), "GPS Speed (km/h)": d["speed_mps"] * 3.6,
           "APPS (%)": d["throttle"] * 100, "Brake (%)": d["brake"] * 100,
           "Steer right (deg)": -d["handwheel_deg"], "Lap": d["lap"], "Moving": d["phase"]}
    path = write_csv(tmp_path / "car.csv", car)
    (tmp_path / "map.yaml").write_text(
        "t_s: {column: 'Time [ms]', scale: 0.001, offset: -5}\n"
        "x_m: East\ny_m: North\n"
        "heading_rad: {column: 'Yaw (deg)', scale: 0.017453292519943295}\n"
        "speed_mps: {column: 'GPS Speed (km/h)', scale: 0.2777777777777778}\n"
        "throttle: {column: 'APPS (%)', scale: 0.01}\nbrake: {column: 'Brake (%)', scale: 0.01}\n"
        "handwheel_deg: {column: 'Steer right (deg)', scale: -1}\n"
        "lap: Lap\nphase: Moving\nbeta_deg: null\n", encoding="utf-8")
    data = columns.read_log(path, columns.load_map(tmp_path / "map.yaml"))
    assert "beta_deg" not in data
    ref = telemetry.Telemetry({k: v for k, v in d.items() if k != "beta_deg"})
    got = telemetry.Telemetry(data)
    n = min(len(got.tg), len(ref.tg))
    for k in ("kmh", "thr", "brk", "hw", "gx", "gy", "u", "v"):
        assert got.ch[k][:n] == pytest.approx(ref.ch[k][:n], abs=1e-4), k
    assert got.lap_start == pytest.approx(ref.lap_start, abs=1e-6)


@pytest.mark.parametrize("text, message", [
    ("speed: GPS\n", "not a field"),
    ("speed_mps: null\n", "required"),
    ("throttle: {scale: 2}\n", "column name"),
    ("throttle: APPS\n", "no column APPS"),
    ("speed_mps: GPS\n", "no column GPS"),
])
def test_a_bad_column_map_stops_with_a_message(tmp_path, text, message):
    path = write_csv(tmp_path / "log.csv", circle_log())
    (tmp_path / "map.yaml").write_text(text, encoding="utf-8")
    with pytest.raises(LogError, match=message):
        columns.read_log(path, columns.load_map(tmp_path / "map.yaml"))


def test_blank_cells_fill_from_their_neighbours_and_time_must_increase(tmp_path):
    (tmp_path / "log.csv").write_text("t_s,x_m,y_m,heading_rad,speed_mps,throttle\n0,0,0,0,1,0.0\n"
                                      "0.1,0.1,0,0,1,\n0.2,0.2,0,0,1,0.5\n", encoding="utf-8")
    data = columns.read_log(tmp_path / "log.csv", columns.load_map())
    assert data["throttle"] == pytest.approx([0.0, 0.25, 0.5])
    (tmp_path / "bad.csv").write_text("t_s,x_m,y_m,heading_rad,speed_mps\n0,0,0,0,1\n0,0,0,0,1\n", encoding="utf-8")
    with pytest.raises(LogError, match="increase"):
        columns.read_log(tmp_path / "bad.csv", columns.load_map())


def test_a_heading_gap_across_pi_fills_the_short_way_and_a_full_heading_stays_as_logged(tmp_path):
    (tmp_path / "log.csv").write_text("t_s,x_m,y_m,heading_rad,speed_mps,throttle\n0,0,0,3.13,1,0.0\n"
                                      "0.1,0.1,0,,1,\n0.2,0.2,0,-3.13,1,0.5\n", encoding="utf-8")
    data = columns.read_log(tmp_path / "log.csv", columns.load_map())
    # Through 0 rad the gap would read as a heading reversal.
    assert data["heading_rad"][1] == pytest.approx(math.pi, abs=1e-4)
    assert data["throttle"] == pytest.approx([0.0, 0.25, 0.5])
    (tmp_path / "full.csv").write_text("t_s,x_m,y_m,heading_rad,speed_mps\n0,0,0,3.13,1\n0.1,0.1,0,-3.13,1\n"
                                       "0.2,0.2,0,3.13,1\n", encoding="utf-8")
    assert columns.read_log(tmp_path / "full.csv", columns.load_map())["heading_rad"].tolist() == [3.13, -3.13, 3.13]


# Display signals


def test_display_smoothing_is_zero_phase_on_a_ramp_and_a_step():
    t = np.arange(0.0, 10.0, 0.01)
    mid = (t > 2) & (t < 8)
    smooth = telemetry.lowpass(t.copy(), 1.5)
    assert np.abs(smooth - t)[mid].max() < 1e-6
    b, a = butter(2, 1.5 / 50)
    # A causal filter of the same cutoff lags the ramp by about 0.15 s.
    assert np.abs(lfilter(b, a, t) - t)[mid].min() > 0.1
    # The step is between samples 499 and 500. A zero-phase response is odd about that point.
    y = telemetry.lowpass((t >= 5.0).astype(float), 1.5)
    seg = y[200:800]
    assert seg + seg[::-1] == pytest.approx(1.0, abs=1e-6)
    assert lfilter(b, a, (t >= 5.0).astype(float))[500] < 0.01


def test_hysteresis_quantization_does_not_flicker_at_a_rounding_edge():
    t = np.arange(0.0, 2.0, 0.01)
    x = 4.5 + 0.2 * np.sin(2 * np.pi * 5 * t)
    assert len(set(np.round(x))) == 2
    q = telemetry.hyst_quant(x, 1.0)
    assert np.count_nonzero(np.diff(q)) == 0
    q = telemetry.hyst_quant(np.r_[x, np.full(10, 6.2)], 1.0)
    assert q[-1] == 6.0 and np.count_nonzero(np.diff(q)) == 1
    g = telemetry.hyst_quant(np.r_[np.full(5, 1.04), np.full(5, 1.06), np.full(5, 1.13)], 0.1)
    assert g == pytest.approx([1.0] * 10 + [1.1] * 5)


def test_the_map_frame_undoes_world_equals_rotation_of_lot_plus_offset():
    ang, u0, v0 = 0.7, 12.0, -3.5
    u, v = np.array([1.0, -4.0, 30.0]), np.array([2.0, 8.0, -1.0])
    c, s = math.cos(ang), math.sin(ang)
    x, y = c * (u + u0) - s * (v + v0), s * (u + u0) + c * (v + v0)
    assert np.column_stack(telemetry.to_map(x, y, (ang, u0, v0))) == pytest.approx(np.column_stack([u, v]))
    tel = telemetry.Telemetry(circle_log(), (ang, u0, v0))
    t = 5.0
    th = (t - SETTLE_S) * V_MPS / R_M
    s = tel.at(t)
    assert (s["u"], s["v"]) == pytest.approx(telemetry.to_map(R_M * math.cos(th), R_M * math.sin(th),
                                                              (ang, u0, v0)), abs=1e-6)


def test_the_g_g_plot_takes_the_lateral_acceleration_from_the_path():
    tel = telemetry.Telemetry(circle_log())
    s = tel.at(SETTLE_S + 0.6 * LAP_S)
    assert s["gy"] == pytest.approx(V_MPS ** 2 / R_M / telemetry.G, rel=0.01)
    assert s["gx"] == pytest.approx(0.0, abs=0.01)


def test_map_inputs_read_lhr_cones_fssim_cones_and_lines(tmp_path):
    (tmp_path / "a.yaml").write_text("lhr_cones:\n- {x: 1, y: 2, size: small}\n- {x: 3, y: 4}\n", encoding="utf-8")
    (tmp_path / "b.yaml").write_text("cones_left: [[1, 2]]\ncones_right: [[3, 4]]\ncones_orange_big: [[5, 6]]\n",
                                     encoding="utf-8")
    assert telemetry.load_cones(tmp_path / "a.yaml").tolist() == [[1, 2], [3, 4]]
    assert telemetry.load_cones(tmp_path / "b.yaml").tolist() == [[1, 2], [3, 4], [5, 6]]
    np.save(tmp_path / "line.npy", np.array([[0.0, 1.0, 2.0, 9.0], [0.5, 3.0, 4.0, 9.0]]))
    assert telemetry.load_line(tmp_path / "line.npy").tolist() == [[1, 2], [3, 4]]
    (tmp_path / "line.csv").write_text("x_m,y_m,speed\n1,2,5\n3,4,5\n", encoding="utf-8")
    assert telemetry.load_line(tmp_path / "line.csv").tolist() == [[1, 2], [3, 4]]
    (tmp_path / "c.yaml").write_text("note: none\n", encoding="utf-8")
    with pytest.raises(LogError):
        telemetry.load_cones(tmp_path / "c.yaml")


# Rendering


def small_hud(beta_deg=0.0):
    d = circle_log(beta_deg=beta_deg)
    tel = telemetry.Telemetry(d)
    line = np.column_stack([d["x_m"], d["y_m"]])
    return hud.Hud(tel, np.array([[R_M + 2, 0.0], [R_M - 2, 0.0]]), line, scale=0.25)


def alpha_at(im, x1, y1, scale=0.25):
    return np.asarray(im)[int(y1 * scale), int(x1 * scale), 3]


def test_a_still_frame_is_rgba_and_transparent_outside_the_panels():
    h = small_hud()
    im = h.frame(6.0, [(4.0, 8.0)])
    assert im.mode == "RGBA" and im.size == (480, 270)
    a = np.asarray(im)
    assert a[0, 0].tolist() == [0, 0, 0, 0]
    assert a[135, 240].tolist() == [0, 0, 0, 0]
    assert alpha_at(im, 48 + 30, 862 + 10) > 200
    assert alpha_at(im, 1920 - 48 - 640 + 500, 862 + 160) > 200
    assert alpha_at(im, 1920 - 48 - 200, 48 + 30) > 200
    assert np.asarray(h.frame(9.0, [(4.0, 8.0)]))[..., 3].max() == 0


def test_panels_fade_in_at_the_start_of_a_window():
    h = small_hud()
    early, full = h.frame(4.05, [(4.0, 8.0)]), h.frame(6.0, [(4.0, 8.0)])
    assert 0 < np.asarray(early)[..., 3].sum() < np.asarray(full)[..., 3].sum()


def test_an_animation_of_zero_shows_the_panels_for_the_whole_window(tmp_path):
    h = small_hud()
    # At the window's ends, a frame with no animation equals a frame well inside a longer window.
    assert np.array_equal(np.asarray(h.frame(4.0, [(4.0, 8.0)], anim=0)), np.asarray(h.frame(4.0, [(3.0, 8.0)])))
    assert np.array_equal(np.asarray(h.frame(8.0, [(4.0, 8.0)], anim=0)), np.asarray(h.frame(8.0, [(4.0, 9.0)])))
    assert np.asarray(h.frame(9.0, [(4.0, 8.0)], anim=0))[..., 3].max() == 0
    path = write_csv(tmp_path / "log.csv", circle_log())
    assert cli.main(["--log", str(path), "--scale", "0.25", "--anim", "0", "still", "--t", "6", "--tag", "a",
                     "--out", str(tmp_path)], stdout=io.StringIO()) == 0


def test_the_slide_highlight_turns_the_right_panel_orange_only_in_a_slide():
    def orange_pixels(beta):
        a = np.asarray(small_hud(beta).frame(6.0, [(4.0, 8.0)])).astype(int)
        right = a[int(862 * 0.25):, int((1920 - 48 - 640) * 0.25):]
        return np.count_nonzero((right[..., 0] > 190) & (abs(right[..., 1] - 0x7F) < 30) & (right[..., 2] < 60))
    assert orange_pixels(0.0) == 0
    assert orange_pixels(15.0) > 20


@pytest.mark.parametrize("line", [[[0.0, 0.0], [0.0, 10.0]], [[0.0, 0.0], [1.0, 10.0]]])
def test_a_tall_course_fits_the_map_above_the_right_panel(line):
    tel = telemetry.Telemetry(circle_log())
    h = hud.Hud(tel, np.zeros((0, 2)), np.array(line), scale=0.25)
    assert h.corner[3] == int(84 + hud.Hud.MAP_MAX_H + 44)
    assert h.corner[1] + h.corner[3] <= hud.Hud.RIGHT[1] - 48
    (x0, y0), (x1, y1) = h.map_tf(*line[0]), h.map_tf(*line[1])
    assert (y0, y1) == pytest.approx((84 + hud.Hud.MAP_MAX_H, 84))
    assert (x0 + x1) / 2 == pytest.approx(22 + (hud.Hud.CORNER_W - 44) / 2)
    assert h.frame(6.0, [(4.0, 8.0)]).size == (480, 270)


def test_a_course_wider_than_tall_keeps_the_width_scale():
    tel = telemetry.Telemetry(circle_log())
    h = hud.Hud(tel, np.zeros((0, 2)), np.array([[0.0, 0.0], [100.0, 10.0], [50.0, 0.0]]))
    assert h.map_tf(0.0, 10.0) == (22.0, 84.0)
    assert h.map_tf(100.0, 0.0) == pytest.approx((22 + 356, 84 + 35.6))
    assert h.corner[3] == 163
    flat = hud.Hud(tel, np.zeros((0, 2)), np.array([[0.0, 0.0], [10.0, 0.0]]))
    assert flat.corner[3] == 128


def test_scale_one_keeps_the_1920_by_1080_layout():
    d = circle_log()
    h = hud.Hud(telemetry.Telemetry(d), np.zeros((0, 2)), np.column_stack([d["x_m"], d["y_m"]]))
    assert h.size() == (1920, 1080) and h.ss == 2 and isinstance(h.ss, int)


# Command line


def test_laps_command_prints_the_crossings(tmp_path):
    path = write_csv(tmp_path / "log.csv", circle_log())
    out = io.StringIO()
    assert cli.main(["--log", str(path), "laps"], stdout=out) == 0
    text = out.getvalue()
    assert f"lap 1: start {SETTLE_S:8.3f}  crossing {SETTLE_S + LAP_S:8.3f}" in text
    assert "t   0.00: LAP 1/3 0:00.00" in text


def test_render_and_still_write_frames_and_a_manifest(tmp_path):
    path = write_csv(tmp_path / "log.csv", circle_log())
    out = io.StringIO()
    assert cli.main(["--log", str(path), "--scale", "0.25", "render", "--windows", "5:5.1", "--fps", "25",
                     "--out", str(tmp_path / "seq")], stdout=out) == 0
    manifest = json.loads((tmp_path / "seq" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["size"] == [480, 270] and manifest["windows"][0]["frames"] == 3
    frame = Image.open(tmp_path / "seq" / manifest["windows"][0]["dir"] / "f_00000.png")
    assert frame.mode == "RGBA" and frame.size == (480, 270)
    assert cli.main(["--log", str(path), "--scale", "0.25", "still", "--t", "6", "--tag", "a",
                     "--out", str(tmp_path)], stdout=out) == 0
    assert Image.open(tmp_path / "still_a_overlay.png").size == (480, 270)
    assert not (tmp_path / "still_a_composite.png").exists()


def test_still_composites_over_a_background_frame(tmp_path):
    path = write_csv(tmp_path / "log.csv", circle_log())
    frames = tmp_path / "frames"
    frames.mkdir()
    for f in range(3):
        Image.new("RGB", (64, 36), (10 * f, 0, 0)).save(frames / f"f_{f:05d}.jpg")
    assert cli.preview_frame(frames, 0.04)[1] == 0
    assert cli.preview_frame(frames, 0.08)[1] == 1
    assert cli.preview_frame(frames, 9.0)[1] == 2
    assert cli.main(["--log", str(path), "--scale", "0.25", "--frames", str(frames), "still", "--t", "0.08",
                     "--tag", "b", "--out", str(tmp_path)], stdout=io.StringIO()) == 0
    assert Image.open(tmp_path / "still_b_composite.png").mode == "RGB"


@pytest.mark.parametrize("argv, message", [
    (["--windows", "5:4"], "end must be after"),
    (["--windows", "a:b"], "START:END"),
])
def test_render_rejects_bad_windows(tmp_path, capsys, argv, message):
    path = write_csv(tmp_path / "log.csv", circle_log())
    with pytest.raises(SystemExit):
        cli.main(["--log", str(path), "render", *argv])
    assert message in capsys.readouterr().err


def test_a_log_error_exits_2_with_a_message(tmp_path, capsys):
    path = write_csv(tmp_path / "log.csv", {k: v for k, v in circle_log().items() if k != "speed_mps"})
    assert cli.main(["--log", str(path), "laps"]) == 2
    assert "no column speed_mps" in capsys.readouterr().err


def test_preview_needs_frames(tmp_path, capsys):
    path = write_csv(tmp_path / "log.csv", circle_log())
    with pytest.raises(SystemExit):
        cli.main(["--log", str(path), "preview"])
    assert "--frames" in capsys.readouterr().err
