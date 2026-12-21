import hashlib
import io
import json
import os
import re
import tracemalloc
import types
from pathlib import Path

import numpy as np
import pytest
import yaml

from beamng import paths
from beamng.media.edit import beats, check, cli, footage, graph, placeholders, plan, render, splice, wav
from beamng.media.edit import edl as edl_mod
from beamng.media.edit.edl import EdlError
from beamng.media.edit.grid import Grid
from beamng.media.finish import luts

EXAMPLE = paths.BEAMNG / "media" / "edit" / "example.yaml"


def links(text):
    made, used = [], []
    for seg in text.replace("\n", "").split(";"):
        seg = seg.strip()
        lead = re.match(r"((?:\[[^\]]+\])*)", seg).group(1)
        trail = re.search(r"((?:\[[^\]]+\])*)$", seg).group(1)
        used += re.findall(r"\[([^\]]+)\]", lead)
        made += re.findall(r"\[([^\]]+)\]", trail)
    return made, used


def assert_wired(text, outputs):
    made, used = links(text)
    assert len(made) == len(set(made)), f"a label is made twice: {sorted(made)}"
    streams = [u for u in used if re.fullmatch(r"\d+:[va]", u)]
    assert sorted(u for u in used if u not in streams) == sorted(m for m in made if m not in outputs)
    return streams


def manual_grid(bpm=120.0, offset=0.0, start=0.0, **kw):
    return Grid.from_edl({"bpm": bpm, "offset": offset, **kw}, start, ".")


def frames(folder, n, name="f_{:05d}.jpg"):
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        (folder / name.format(i)).write_bytes(b"x")
    return folder


def shots_edl(shots, fps=30, **extra):
    return {"output": {"fps": fps}, "shots": shots, **extra}


def segment(edl, tmp_path, i=0, draft=False, **ctx_kw):
    fps = int(edl["output"]["fps"])
    pl = plan.build(edl, tmp_path, fps)
    ctx = graph.Ctx(edl, tmp_path, draft, fps, tmp_path / "work", **ctx_kw)
    return graph.build_segment(pl["shots"][i], i, ctx), ctx, pl


def graph_file(args):
    return Path(args[args.index("-/filter_complex") + 1])


def write_output(args, *_):
    Path(args[-1]).write_bytes(b"clip")
    return 1.0


# Beat grid and snapping


def test_a_cut_snaps_to_the_nearest_beat():
    g = manual_grid()
    assert g.snap(1.24, "beat", 0.0) == 1.0
    assert g.snap(1.26, "beat", 0.0) == 1.5


def test_a_tie_goes_to_the_earlier_beat():
    assert manual_grid().snap(1.25, "beat", 0.0) == 1.0


def test_a_snap_never_lands_at_or_before_the_floor():
    g = manual_grid()
    assert g.snap(0.1, "beat", 0.25) == 0.5
    assert g.snap(0.5, "beat", 0.5) == 1.0


def test_bar_snaps_to_downbeats_from_the_downbeat_index():
    g = manual_grid(downbeat=1)
    assert g.snap(2.0, "bar", 0.0) == 2.5
    assert g.snap(1.4, "bar", 0.0) == 0.5
    assert g.bar_beat(2.5) == "2.1" and g.bar_beat(3.0) == "2.2"


def test_half_snaps_to_beats_and_their_midpoints():
    assert manual_grid().snap(1.13, "half", 0.0) == 1.25
    assert manual_grid().snap(1.4, "none", 0.0) == 1.4


def test_an_unknown_snap_mode_is_a_clear_error():
    with pytest.raises(EdlError, match="unknown snap mode 'quarter'"):
        manual_grid().snap(1.0, "quarter", 0.0)


def test_music_start_moves_the_grid_onto_the_video_timeline():
    assert manual_grid(offset=0.37, start=0.37).beat_time(1) == pytest.approx(0.5)
    assert manual_grid(offset=0.37, start=0.0).beat_time(0) == pytest.approx(0.37)


def test_the_grid_continues_at_the_period_past_both_ends(tmp_path):
    (tmp_path / "g.json").write_text(json.dumps({"beats": [1.0, 1.5, 2.0, 2.5], "period": 0.5}), encoding="utf-8")
    g = Grid.from_edl({"grid": "g.json"}, 0.0, tmp_path)
    assert g.beat_time(-2) == pytest.approx(0.0) and g.beat_time(10) == pytest.approx(6.0)
    assert g.snap(7.1, "beat", 0.0) == pytest.approx(7.0)


def test_a_spliced_grid_keeps_the_song_bar_numbers(tmp_path):
    down = [0.0, 2.0, 4.0, 6.0]
    data = {"beats": list(np.arange(0, 8, 0.5)), "period": 0.5, "downbeats": down, "downbeat_bars": [1, 2, 89, 90]}
    (tmp_path / "g.json").write_text(json.dumps(data), encoding="utf-8")
    g = Grid.from_edl({"grid": "g.json"}, 0.0, tmp_path)
    assert g.bar_time(89) == 4.0 and g.bar_beat(4.5) == "89.2" and g.bar_beat(10.0) == "92.1"
    with pytest.raises(EdlError, match="bar 40 is not in the grid"):
        g.bar_time(40)


def test_a_missing_grid_file_is_a_clear_error(tmp_path):
    with pytest.raises(EdlError, match="does not exist"):
        Grid.from_edl({"grid": "nope.json"}, 0.0, tmp_path)


@pytest.mark.parametrize("bpm, max_ms", [(120.0, 1e-6), (128.0, 1000 / 60)])
def test_edit_points_are_whole_frames_within_half_a_frame_of_the_beat(bpm, max_ms, tmp_path):
    edl = shots_edl([{"source": {"color": "#000000"}, "dur": d} for d in (1.1, 0.9, 1.7, 2.2)],
                    beats={"bpm": bpm})
    pl = plan.build(edl, tmp_path, 30)
    for c in pl["cuts"][1:]:
        _, d = pl["grid"].nearest(c / 30)
        assert abs(d) * 1000 <= max_ms + 1e-9


# Beat estimation


def test_the_estimate_finds_the_tempo_phase_and_bar_of_synthetic_music():
    x, truth, down = placeholders.make_music(bpm=128.0, first_beat=0.37, duration=16.0, sr=beats.SR, seed=7)
    out, _ = beats.analyze(x.mean(axis=1))
    assert out["method"] == "estimated"
    assert out["bpm"] == pytest.approx(128.0, abs=0.01)
    assert len(out["beats"]) == len(truth)
    assert np.abs(np.array(out["beats"]) - truth).max() < 0.002
    assert out["downbeat_index"] == 0 and out["downbeats"][0] == pytest.approx(down[0], abs=0.002)
    assert out["confidence"] > 0.9


def test_the_estimate_finds_a_click_track_and_its_accents():
    sr, period = beats.SR, 60 / 100.0
    y = np.zeros(12 * sr)
    n = int(0.01 * sr)
    click = np.sin(2 * np.pi * 1000 * np.arange(n) / sr) * np.exp(-np.arange(n) / (0.002 * sr))
    for k, t in enumerate(np.arange(0.25, 12, period)):
        i = int(round(t * sr))
        y[i:i + n] += click[:len(y) - i] * (1.0 if k % 4 == 2 else 0.5)
    out, _ = beats.analyze(y)
    assert out["bpm"] == pytest.approx(100.0, abs=0.01) and out["first_beat"] == pytest.approx(0.25, abs=0.002)
    assert out["downbeat_index"] == 2
    assert beats.analyze(y, downbeat=1)[0]["downbeat_index"] == 1


def test_a_manual_grid_skips_the_estimate_and_still_scores_it():
    x, _, _ = placeholders.make_music(bpm=120.0, first_beat=0.37, duration=8.0, sr=beats.SR, seed=2)
    out, _ = beats.analyze(x.mean(axis=1), bpm=120.0, offset=0.37)
    assert out["method"] == "manual" and out["bpm"] == 120.0 and out["first_beat"] == pytest.approx(0.37)
    assert out["attack_hit_rate"] > 0.9
    tempo, _ = beats.analyze(x.mean(axis=1), bpm=120.0)
    assert tempo["method"] == "manual-tempo" and tempo["first_beat"] == pytest.approx(0.37, abs=0.002)


@pytest.mark.parametrize("kw, message", [({"offset": 0.1}, "offset needs bpm"), ({"bpm": -1}, "positive"),
                                         ({"min_bpm": 150, "max_bpm": 100}, "below")])
def test_bad_estimate_options_are_clear_errors(kw, message):
    with pytest.raises(beats.BeatsError, match=message):
        beats.analyze(np.zeros(2 * beats.SR), **kw)


def test_less_than_a_second_of_audio_is_a_clear_error():
    with pytest.raises(beats.BeatsError, match="less than 1 s"):
        beats.analyze(np.ones(beats.SR // 2))


def test_silence_gives_no_estimate_but_a_manual_grid_still_works():
    silence = np.zeros(4 * beats.SR)
    for kw in ({}, {"bpm": 120.0}):
        with pytest.raises(beats.BeatsError, match="no onsets"):
            beats.analyze(silence, **kw)
    out, _ = beats.analyze(silence, bpm=120.0, offset=0.25)
    assert out["method"] == "manual" and out["beats"][:3] == [0.25, 0.75, 1.25] and out["confidence"] == 0.0


def test_a_grid_with_no_beat_or_downbeat_in_the_audio_is_a_clear_error(tmp_path):
    y = np.zeros(2 * beats.SR)
    with pytest.raises(beats.BeatsError, match="downbeat index 3 is past the last beat: the grid has 2 beats"):
        beats.analyze(y, bpm=60.0, offset=0.0, downbeat=3)
    with pytest.raises(beats.BeatsError, match="no beat inside the 2.00 s"):
        beats.analyze(y, bpm=10.0, offset=3.0)
    assert beats.analyze(y, bpm=60.0, offset=0.0, downbeat=1)[0]["downbeats"] == [1.0]
    (tmp_path / "g.json").write_text(json.dumps({"beats": [0.0, 1.0], "period": 1.0, "downbeats": []}),
                                     encoding="utf-8")
    with pytest.raises(EdlError, match="the beat grid has no downbeat"):
        Grid.from_edl({"grid": "g.json"}, 0.0, tmp_path)


# Placeholder audio and WAV files


def test_the_placeholder_music_is_seeded_and_puts_the_beats_where_it_says():
    a, beat_times, down = placeholders.make_music(bpm=120.0, first_beat=0.37, duration=4.0, sr=beats.SR)
    b, _, _ = placeholders.make_music(bpm=120.0, first_beat=0.37, duration=4.0, sr=beats.SR)
    assert np.array_equal(a, b) and a.shape == (4 * beats.SR, 2)
    assert beat_times == pytest.approx([0.37, 0.87, 1.37, 1.87, 2.37, 2.87, 3.37, 3.87])
    assert down == pytest.approx([0.37, 2.37])


def test_the_buzzer_and_the_door_have_their_lengths():
    assert placeholders.buzzer(sr=beats.SR).shape == (int(1.2 * beats.SR), 2)
    door = placeholders.garage_door(sr=beats.SR)
    assert door.shape == (4 * beats.SR, 2) and np.isfinite(door).all()
    assert abs(door[-1]).max() < 0.01 * abs(door).max()


def test_write_all_writes_three_wavs_at_their_peaks(tmp_path):
    out = io.StringIO()
    files = placeholders.write_all(tmp_path, out)
    assert [f.name for f in files] == ["music_120bpm.wav", "buzzer.wav", "garage_door.wav"]
    x, sr = wav.read(files[1])
    assert sr == 48000 and x.shape == (57600, 2)
    assert 20 * np.log10(np.abs(x).max()) == pytest.approx(-3.0, abs=0.01)
    assert "peak -1.0 dBFS" in out.getvalue()


@pytest.mark.parametrize("bits, tol", [(16, 1 / 32767), (24, 1 / 8388607)])
def test_wav_round_trip(bits, tol, tmp_path):
    x = np.stack([np.linspace(-1, 1, 101), np.linspace(0.5, -0.5, 101)], 1)
    wav.write(tmp_path / "a.wav", x, 44100, bits=bits)
    y, sr = wav.read(tmp_path / "a.wav")
    assert sr == 44100 and np.abs(y - x).max() <= tol
    with pytest.raises(ValueError, match="16 or 24"):
        wav.write(tmp_path / "b.wav", x, 44100, bits=8)


# Music splice


def splice_grid():
    b = list(np.arange(0.0, 16.0, 0.5))
    return {"beats": b, "downbeats": b[::4], "period": 0.5, "bpm": 120.0, "beats_per_bar": 4}


def test_a_splice_joins_two_downbeats_and_shifts_the_grid():
    sr = 1000
    x = np.stack([np.arange(16 * sr) / (32 * sr)] * 2, 1)
    y, info, _ = splice.splice(x, sr, splice_grid(), 2, 5, xfade_ms=20.0, grid_name="g.json")
    sp = info["splice"]
    assert (sp["song_out_s"], sp["song_in_s"], sp["shift_s"], sp["at_s"]) == (2.0, 8.0, 6.0, 2.0)
    assert len(y) == len(x) - 6 * sr
    assert info["downbeat_bars"] == [1, 5, 6, 7, 8] and info["downbeats"] == [0.0, 2.0, 4.0, 6.0, 8.0]
    assert info["beats"][:6] == [0.0, 0.5, 1.0, 1.5, 2.0, 2.5]
    assert info["method"] == "spliced from g.json: bars 1-1 then 5-end" and info["gain_db"] == 0.0
    assert y[3 * sr, 0] == pytest.approx(x[9 * sr, 0])


def test_the_splice_crossfade_is_equal_power():
    sr, half = 1000, 20
    x = np.zeros((16 * sr, 2))
    x[:4 * sr] = 0.5
    y, _, _ = splice.splice(x, sr, splice_grid(), 2, 5, xfade_ms=40.0)
    th = (np.arange(2 * half) + 0.5) / (2 * half) * (np.pi / 2)
    assert y[2 * sr - half:2 * sr + half, 0] == pytest.approx(0.5 * np.cos(th))
    assert np.cos(th) ** 2 + np.sin(th) ** 2 == pytest.approx(np.ones(2 * half))


def test_a_loud_song_is_scaled_to_minus_1_dbfs():
    x = np.zeros((16 * 1000, 2))
    x[500] = 1.5
    y, info, peak = splice.splice(x, 1000, splice_grid(), 2, 5)
    assert peak == pytest.approx(1.5) and np.abs(y).max() == pytest.approx(10 ** (-1 / 20))
    assert info["gain_db"] == pytest.approx(20 * np.log10(10 ** (-1 / 20) / 1.5), abs=0.01)


@pytest.mark.parametrize("out_bar, in_bar", [(5, 2), (0, 3), (2, 9)])
def test_bad_splice_bars_are_clear_errors(out_bar, in_bar):
    with pytest.raises(splice.SpliceError, match="out bar < in bar"):
        splice.splice(np.zeros((16000, 2)), 1000, splice_grid(), out_bar, in_bar)


@pytest.mark.parametrize("xfade_ms", [-10.0, -0.001, float("nan"), float("inf")])
def test_a_negative_or_non_finite_crossfade_is_a_clear_error(xfade_ms):
    with pytest.raises(splice.SpliceError, match="the crossfade must be 0 ms or more"):
        splice.splice(np.zeros((16000, 2)), 1000, splice_grid(), 2, 5, xfade_ms=xfade_ms)


def test_a_zero_crossfade_is_a_hard_splice():
    sr = 1000
    x = np.stack([np.arange(16 * sr) / (32 * sr)] * 2, 1)
    y, info, _ = splice.splice(x, sr, splice_grid(), 2, 5, xfade_ms=0.0)
    assert len(y) == len(x) - 6 * sr and info["splice"]["xfade_ms"] == 0.0
    assert y[2 * sr - 1, 0] == x[2 * sr - 1, 0] and y[2 * sr, 0] == x[8 * sr, 0]


def test_a_second_splice_keeps_the_song_bar_numbers():
    x = np.zeros((16000, 2))
    g = {**splice_grid(), "downbeat_bars": [1, 2, 8, 9, 10, 11, 12, 13]}
    _, info, _ = splice.splice(x, 1000, g, 2, 4)
    assert info["downbeat_bars"] == [1, 9, 10, 11, 12, 13]
    with pytest.raises(splice.SpliceError, match="8 downbeats but 3 downbeat_bars"):
        splice.splice(x, 1000, {**g, "downbeat_bars": [1, 2, 3]}, 2, 4)


# EDL loading


def test_load_reads_a_mapping_with_shots(tmp_path):
    p = tmp_path / "e.yaml"
    p.write_text("shots:\n  - {source: {color: '#000000'}, dur: 1}\n", encoding="utf-8")
    edl, path = edl_mod.load(p)
    assert path == p.resolve() and edl["shots"][0]["dur"] == 1


@pytest.mark.parametrize("text, message", [
    ("- a\n- b\n", "not a YAML mapping"),
    ("output: {fps: 30}\n", "has no shots"),
    ("shots: []\n", "has no shots"),
    ("shots: [3]\n", "shot 0 is not a mapping"),
    ("shots: [{dur: 1}]\nsfx: {file: a.wav}\n", "'sfx' is not a list"),
    ("shots: [{dur: 1}]\nbeats: 120\n", "'beats' is not a mapping"),
    ("shots: [{dur: 1\n", "not valid YAML"),
])
def test_bad_edl_files_are_clear_errors(text, message, tmp_path):
    p = tmp_path / "e.yaml"
    p.write_text(text, encoding="utf-8")
    with pytest.raises(EdlError, match=message):
        edl_mod.load(p)
    with pytest.raises(EdlError, match="does not exist"):
        edl_mod.load(tmp_path / "nope.yaml")


def test_paths_resolve_against_the_edl_folder_and_outputs_default_to_out(tmp_path):
    p = tmp_path / "cuts" / "v1.yaml"
    assert edl_mod.output_path({}, p) == paths.SIMULATION / "out" / "beamng" / "media" / "edit" / "v1.mp4"
    assert edl_mod.output_path({}, p, draft=True).name == "v1_draft.mp4"
    assert edl_mod.output_path({"output": {"file": "../r/x.mp4"}}, p) == (tmp_path / "r" / "x.mp4").resolve()
    assert edl_mod.output_path({"output": {"file": "x.mp4"}}, p, override=tmp_path / "o.mp4") == tmp_path / "o.mp4"
    assert edl_mod.work_dir({}, p) == edl_mod.OUT / "_work" / "v1"
    assert edl_mod.work_dir({"work_dir": "w"}, p) == (tmp_path / "cuts" / "w").resolve()
    ctx = graph.Ctx({}, tmp_path / "cuts", False, 30, tmp_path / "work")
    assert ctx.path("frames/f_%05d.jpg") == str(tmp_path / "cuts" / "frames" / "f_%05d.jpg")


# Plan


def test_defaults_merge_into_every_shot_and_ids_default(tmp_path):
    edl = shots_edl([{"dur": 1}, {"id": "b", "dur": 1, "source": {"fps": 50}}],
                    defaults={"source": {"pattern": "f/f_%05d.jpg", "fps": 100}, "grade": "gopro"})
    pl = plan.build(edl, tmp_path, 30)
    a, b = pl["shots"]
    assert a["id"] == "s00" and a["source"] == {"pattern": "f/f_%05d.jpg", "fps": 100}
    assert b["id"] == "b" and b["source"] == {"pattern": "f/f_%05d.jpg", "fps": 50} and b["grade"] == "gopro"
    assert edl["defaults"]["source"]["fps"] == 100


def test_a_shot_source_of_another_kind_replaces_the_default_source(tmp_path):
    default = {"pattern": "f/f_%05d.jpg", "fps": 100, "start_number": 3}
    edl = shots_edl([{"dur": 1, "source": {"video": "clip.mp4"}}, {"dur": 1, "source": {"fps": 50}},
                     {"dur": 1, "source": {"film": "V05"}}, {"dur": 1, "source": {"slate": "x"}}, {"dur": 1}],
                    defaults={"source": default})
    assert [s["source"] for s in plan.build(edl, tmp_path, 30)["shots"]] == [
        {"video": "clip.mp4"}, {**default, "fps": 50}, {"film": "V05"}, {"slate": "x"}, default]
    card = shots_edl([{"dur": 1, "source": {"slate": "x"}}], defaults={"source": {"color": "#000000"}})
    assert plan.build(card, tmp_path, 30)["shots"][0]["source"] == {"color": "#000000", "slate": "x"}
    frames(tmp_path / "f", 100)
    edl = shots_edl([{"dur": 1.0, "source": {"pattern": "f/f_%05d.jpg", "fps": 100}}],
                    defaults={"source": {"color": "#000000"}})
    args = segment(edl, tmp_path)[0]["args"]
    assert str(tmp_path / "f" / "f_%05d.jpg") in args and "lavfi" not in args


def test_lengths_come_from_dur_beats_bars_or_out(tmp_path):
    edl = shots_edl([{"dur": 1.0}, {"beats": 3}, {"bars": 1}, {"in": 2.0, "out": 3.0, "speed": 0.5}],
                    beats={"bpm": 120, "snap": "none"})
    pl = plan.build(edl, tmp_path, 30)
    assert [s["_want"] for s in pl["shots"]] == pytest.approx([1.0, 1.5, 2.0, 2.0])
    assert pl["cuts"] == [0, 30, 75, 135, 195] and pl["total_frames"] == 195


def test_a_speed_ramp_integrates_exactly():
    kf = plan.parse_speed([[1.0, 0.5], [0.0, 1.0]])
    assert kf == [(0.0, 1.0), (1.0, 0.5)]
    v, cum = plan.remap_grid(kf, -0.5, 2.0)
    assert np.interp(0.0, v, cum) == 0.0 and cum[0] == pytest.approx(-0.5)
    assert np.interp(1.0, v, cum) == pytest.approx(0.75) and cum[-1] == pytest.approx(1.25)
    assert plan.dur_for_out(kf, 1.25) == pytest.approx(2.0, abs=1e-9)


@pytest.mark.parametrize("spec", [0, -1.0, [[0, 1.0], [1, 0.0]], [], "fast", [[0]]])
def test_a_bad_speed_is_a_clear_error(spec):
    with pytest.raises(EdlError, match="speed"):
        plan.parse_speed(spec)


def test_transitions_overlap_by_whole_even_frames(tmp_path):
    edl = shots_edl([{"dur": 2.0}, {"dur": 2.0, "transition": "fade"}, {"dur": 2.0, "transition": "whip"},
                     {"dur": 2.0, "transition": {"type": "dip", "dur": 0.6}},
                     {"dur": 2.0, "transition": {"xfade": "circleopen", "dur": 0.01}}], fps=50)
    s = plan.build(edl, None, 50)["shots"]
    assert [x["_tr"]["frames"] for x in s] == [0, 24, 16, 30, 2]
    assert [x["_tr"]["overlap"] for x in s] == [0, 24, 16, 0, 2]
    assert (s[0]["_hout"], s[1]["_hin"], s[1]["_hout"], s[2]["_hin"]) == (12, 12, 8, 8)
    assert (s[2]["_dip_out"], s[3]["_dip_in"], s[3]["_hin"]) == (15, 15, 0)
    assert s[4]["_tr"]["type"] == "xfade"


def test_a_transition_mapping_with_no_type_is_a_cut(tmp_path):
    edl = shots_edl([{"dur": 1}, {"dur": 1, "transition": {}}, {"dur": 1, "transition": {"dur": 0.3}},
                     {"dur": 1, "transition": {"xfade": "circleopen"}}])
    s = plan.build(edl, tmp_path, 30)["shots"]
    assert [(x["_tr"]["type"], x["_tr"]["frames"]) for x in s] == [("cut", 0), ("cut", 0), ("cut", 0), ("xfade", 16)]


@pytest.mark.parametrize("shots, extra, message", [
    ([{"dur": 1}, {"dur": 1, "transition": "spin"}], {}, "shot s01: unknown transition 'spin'"),
    ([{"dur": 1}, {"dur": 1, "transition": 3}], {}, "give a type name"),
    ([{"source": {}}], {}, "shot s00: give dur, beats, bars or out"),
    ([{"beats": 4}], {}, "beats and bars need a beat grid"),
    ([{"dur": -1}], {}, "must be positive"),
    ([{"dur": 0.2}, {"dur": 1, "transition": {"type": "fade", "dur": 1.0}}], {}, "longer than the shot"),
    ([{"dur": 1}], {"beats": {"bpm": 120, "snap": "eighth"}}, "unknown snap mode"),
    ([{"dur": 1}], {"beats": {"bpm": 0}}, "positive"),
    ([{"in": 2.0, "out": 2.0}], {}, "shot s00: out 2 s must be after in 2 s"),
    ([{"in": 2.0, "out": 1.0, "speed": 0.5}], {}, "shot s00: out 1 s must be after in 2 s"),
])
def test_bad_plans_are_clear_errors(shots, extra, message, tmp_path):
    with pytest.raises(EdlError, match=message):
        plan.build(shots_edl(shots, **extra), tmp_path, 30)


def test_a_snapped_cut_is_never_shorter_than_0_25_s(tmp_path):
    pl = plan.build(shots_edl([{"dur": 0.05}, {"dur": 0.6}], beats={"bpm": 120}), tmp_path, 30)
    assert pl["cuts"][1] == 15
    assert pl["shots"][0]["_snapped_from"] == pytest.approx(0.05)


def test_the_plan_json_has_the_final_shot_times(tmp_path):
    edl = shots_edl([{"id": "a", "dur": 1.0, "note": "n"}, {"id": "b", "dur": 1.0, "in": 2.5, "speed": 0.5}],
                    beats={"bpm": 120})
    pl = plan.build(edl, tmp_path, 30)
    path = plan.write_json(pl, tmp_path / "x.mp4")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert path.name == "x.plan.json" and data["frames"] == 60 and data["duration"] == 2.0
    assert data["shots"][1] | {"transition": None} == {
        "id": "b", "start": 1.0, "end": 2.0, "start_frame": 30, "end_frame": 60, "transition": None, "in": 2.5,
        "speed": 0.5, "freeze": None, "note": "", "song_bar": "1.3"}
    assert "a" in plan.table(pl) and "end 2.000 s, 60 frames" in plan.table(pl)


# Shot graphs


def test_a_shot_graph_is_wired_with_the_grade_after_the_scale(tmp_path):
    frames(tmp_path / "f", 300)
    frames(tmp_path / "ov", 100, "o_{:05d}.png")
    (tmp_path / "logo.png").write_bytes(b"x")
    edl = shots_edl([{"source": {"pattern": "f/f_%05d.jpg", "fps": 100}, "in": 0.5, "dur": 1.0,
                      "overlay": {"pattern": "ov/o_%05d.png", "fps": 30, "dur": 0.5},
                      "title": {"shade": 0.4, "bar": {"y": 4}, "images": [{"file": "logo.png"}],
                                "lines": [{"text": "A"}, {"text": "B: '50%'"}]}}])
    seg, ctx, _ = segment(edl, tmp_path)
    streams = assert_wired(seg["graph"], outputs=("vout",))
    assert sorted(streams) == ["0:v", "1:v", "2:v"]
    first = seg["graph"].split(";")[0]
    assert first.index("scale=1920:1080:flags=lanczos") < first.index("format=gbrp") < first.index("lut3d")
    assert seg["graph"].index("[g]") < seg["graph"].index("overlay=0:0:eof_action")
    assert ctx.luts == {"lhr_golden"} and "work/luts/lhr_golden.cube" in seg["graph"].replace("\\", "/")
    assert seg["args"][seg["args"].index("-/filter_complex") + 1] == str(seg["gfile"])
    assert seg["warn"] == []


def test_the_title_text_goes_through_a_file_so_any_character_is_safe(tmp_path):
    edl = shots_edl([{"source": {"color": "#000000"}, "dur": 1.0,
                      "title": {"lines": [{"text": "50%: it's on"}]}}])
    seg, ctx, _ = segment(edl, tmp_path)
    m = re.search(r"textfile=(text/[0-9a-f]+\.txt):expansion=none", seg["graph"])
    assert (ctx.work / m.group(1)).read_text(encoding="utf-8") == "50%: it's on"


def test_titles_and_slates_default_to_pillows_built_in_font(tmp_path):
    edl = shots_edl([{"source": {"slate": "V07 track"}, "dur": 1.0}])
    seg, ctx, pl = segment(edl, tmp_path)
    m = re.search(r"fontfile=(fonts/[^:]+\.ttf)", seg["graph"])
    assert (ctx.work / m.group(1)).stat().st_size > 1000
    assert pl["shots"][0]["grade"] == "title" and "lut3d" not in seg["graph"]


def test_a_font_from_the_edl_is_copied_next_to_the_work_dir(tmp_path):
    (tmp_path / "Brand.ttf").write_bytes(b"font")
    edl = shots_edl([{"source": {"color": "#000000"}, "dur": 1.0, "title": {"lines": [{"text": "A"}]}}],
                    font="Brand.ttf")
    seg, ctx, _ = segment(edl, tmp_path)
    name = f"Brand_{hashlib.sha1(b'font', usedforsecurity=False).hexdigest()[:12]}.ttf"
    assert f"fontfile=fonts/{name}:" in seg["graph"] and (ctx.work / "fonts" / name).read_bytes() == b"font"
    edl["shots"][0]["title"]["lines"][0]["font"] = "Missing.ttf"
    with pytest.raises(EdlError, match="Missing.ttf does not exist"):
        segment(edl, tmp_path)


def test_two_fonts_with_one_name_stage_apart_and_change_the_clip(tmp_path):
    for folder, data in (("a", b"font A"), ("b", b"font B"), ("c", b"font A")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "Brand.ttf").write_bytes(data)
    edl = shots_edl([{"source": {"color": "#000000"}, "dur": 1.0, "title": {"lines": [{"text": "A"}]}}])
    segs = []
    for folder in "abc":
        edl["font"] = f"{folder}/Brand.ttf"
        seg, ctx, _ = segment(edl, tmp_path)
        segs.append((re.search(r"fontfile=(fonts/[^:]+):", seg["graph"]).group(1), seg["out"]))
    (fa, a), (fb, b), (fc, c) = segs
    assert fa != fb and a != b and (fc, c) == (fa, a)
    assert (ctx.work / fa).read_bytes() == b"font A" and (ctx.work / fb).read_bytes() == b"font B"


def test_dips_fade_after_the_conversion_to_yuv(tmp_path):
    edl = shots_edl([{"source": {"color": "#FF9404"}, "dur": 1.0},
                     {"source": {"color": "#005F86"}, "dur": 1.0, "transition": {"type": "dip", "dur": 0.4}}])
    seg, _, _ = segment(edl, tmp_path, i=0)
    last = seg["graph"].split(";")[-1]
    assert last.index("format=yuv420p") < last.index("fade=t=out:st=0.8000:d=0.2000")


def test_a_grade_variant_overrides_the_preset_and_rejects_unknown_settings(tmp_path):
    edl = shots_edl([{"source": {"color": "#000000"}, "dur": 1.0,
                      "grade": {"preset": "garage_night", "glow": [0.85, 0.08, [1.0, 0.72, 0.5]]}}])
    seg, ctx, _ = segment(edl, tmp_path)
    assert "all_opacity=0.080" in seg["graph"] and "lhr_night.cube" in seg["graph"] and ctx.luts == {"lhr_night"}
    edl["shots"][0]["grade"] = {"preset": "course", "glo": 0.1}
    with pytest.raises(EdlError, match="no setting 'glo'"):
        segment(edl, tmp_path)
    edl["shots"][0]["grade"] = "sepia"
    with pytest.raises(EdlError, match="unknown grade 'sepia'"):
        segment(edl, tmp_path)


@pytest.mark.parametrize("grade, expect", [
    ("golden", "colorbalance=rs=-0.03"), ("none", None), ({"filter": "eq=gamma=1.1"}, "eq=gamma=1.1"),
    ({"pre": "curves=all='0/0 1/0.66'", "preset": "title"}, "curves=all='0/0 1/0.66',format=gbrp,vignette"),
])
def test_every_grade_form_lands_in_the_grade_slot(grade, expect, tmp_path):
    edl = shots_edl([{"source": {"color": "#000000"}, "dur": 1.0, "grade": grade}])
    first = segment(edl, tmp_path)[0]["graph"].split(";")[0]
    if expect is None:
        assert first.split("format=gbrp")[1] == "[g]"
    else:
        assert first.index("format=gbrp") < first.index(expect)


def test_the_spill_grade_builds_the_roll_off_at_the_frame_size(tmp_path):
    edl = shots_edl([{"source": {"color": "#000000"}, "dur": 2.0,
                      "grade": {"preset": "garage_night", "spill": {"t_off": 1.0, "fade": 0.4}}}])
    seg, _, _ = segment(edl, tmp_path)
    assert "[fxsp1]scale=480:270:flags=area" in seg["graph"] and "clip((1.0-T)/0.4,0,1)" in seg["graph"]
    assert seg["graph"].index("[fxsp0][fxspm]blend") < seg["graph"].index("lut3d")
    assert_wired(seg["graph"], outputs=("vout",))
    draft, _, _ = segment(edl, tmp_path, draft=True)
    assert "scale=240:135:flags=area" in draft["graph"] and "1920" not in draft["graph"]
    edl["shots"][0]["grade"]["spill"] = {"t": 1.0}
    with pytest.raises(EdlError, match="unknown key t"):
        segment(edl, tmp_path)


@pytest.mark.parametrize("mblur, src_fps, expect", [
    ("flow180", 100, "minterpolate=fps=400:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,tmix=frames=7,fps=30"),
    ("flow180x8s96", 100, "minterpolate=fps=800:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1:search_param=96,"
                          "tmix=frames=13,fps=30"),
    ("flow90x16s160", 100, "fps=1600:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1:search_param=160,"
                           "tmix=frames=13,fps=30"),
    ("flow", 50, "minterpolate=fps=400:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,tmix=frames=7,fps=30"),
])
def test_motion_blur_runs_on_the_source_frames(mblur, src_fps, expect, tmp_path):
    frames(tmp_path / "f", 300)
    edl = shots_edl([{"source": {"pattern": "f/f_%05d.jpg", "fps": src_fps}, "dur": 1.0, "mblur": mblur}])
    seg, _, pl = segment(edl, tmp_path)
    first = seg["graph"].split(";")[0]
    assert expect in first and first.index("tmix") < first.index("setpts='(")
    assert pl["shots"][0]["_interp"] == "none"


def test_motion_blur_none_or_a_draft_adds_no_blur(tmp_path):
    frames(tmp_path / "f", 300)
    for mblur, draft in (("none", False), (None, False), ("flow180", True)):
        edl = shots_edl([{"source": {"pattern": "f/f_%05d.jpg", "fps": 25}, "dur": 1.0, "speed": 0.4,
                          "mblur": mblur}])
        seg, _, pl = segment(edl, tmp_path, draft=draft)
        assert "tmix" not in seg["graph"]
        assert pl["shots"][0]["_interp"] == "mci"
    edl["shots"][0]["mblur"] = "optical"
    with pytest.raises(EdlError, match="shot s00: mblur 'optical'"):
        segment(edl, tmp_path)


def test_slow_motion_blur_keeps_the_source_rate_and_shortens_the_shutter(tmp_path):
    frames(tmp_path / "f", 300)
    edl = shots_edl([{"source": {"pattern": "f/f_%05d.jpg", "fps": 100}, "dur": 1.0, "speed": 0.4,
                      "mblur": "flow180"}], fps=50)
    first = segment(edl, tmp_path)[0]["graph"].split(";")[0]
    assert "tmix=frames=2,fps=100" in first


@pytest.mark.parametrize("fps, tmix", [(30, "tmix=frames=3,fps=100"), (50, "tmix=frames=2,fps=100"), (60, None)])
def test_slow_motion_blur_takes_its_shutter_from_the_project_fps(fps, tmix, tmp_path):
    # 180 deg at the project fps, shortened 0.4 times, on 400 fps in-betweens.
    frames(tmp_path / "f", 300)
    edl = shots_edl([{"source": {"pattern": "f/f_%05d.jpg", "fps": 100}, "dur": 1.0, "speed": 0.4,
                      "mblur": "flow180"}], fps=fps)
    first = segment(edl, tmp_path)[0]["graph"].split(";")[0]
    assert (tmix in first) if tmix else ("tmix" not in first and "fps=100" in first)


@pytest.mark.parametrize("src_fps, speed, interp", [(25, 0.4, "mci"), (100, 0.4, "none"), (25, 1.0, "none")])
def test_auto_interpolation_runs_only_when_slow_motion_runs_out_of_frames(src_fps, speed, interp, tmp_path):
    frames(tmp_path / "f", 300)
    edl = shots_edl([{"source": {"pattern": "f/f_%05d.jpg", "fps": src_fps}, "dur": 1.0, "speed": speed}])
    seg, _, pl = segment(edl, tmp_path)
    assert pl["shots"][0]["_interp"] == interp
    assert ("minterpolate=fps=30" in seg["graph"]) == (interp == "mci")


def test_a_freeze_holds_one_source_frame(tmp_path):
    frames(tmp_path / "f", 300)
    edl = shots_edl([{"source": {"pattern": "f/f_%05d.jpg", "fps": 100}, "dur": 1.0, "freeze": 1.23}])
    seg, _, _ = segment(edl, tmp_path)
    assert "-start_number" in seg["args"] and seg["args"][seg["args"].index("-start_number") + 1] == "123"
    assert "trim=end_frame=1,tpad=stop_mode=clone" in seg["graph"]


def test_a_short_source_holds_its_last_frame_with_a_warning(tmp_path):
    frames(tmp_path / "f", 50)
    edl = shots_edl([{"source": {"pattern": "f/f_%05d.jpg", "fps": 100}, "in": 0.2, "dur": 1.0}])
    assert "last frame held" in segment(edl, tmp_path)[0]["warn"][0]


def test_the_last_frame_holds_to_the_end_of_a_long_shot(tmp_path):
    frames(tmp_path / "f", 100)
    edl = shots_edl([{"source": {"pattern": "f/f_%05d.jpg", "fps": 100}, "dur": 10.0}])
    seg = segment(edl, tmp_path)[0]
    hold = float(re.search(r"tpad=stop_mode=clone:stop_duration=([\d.]+),scale", seg["graph"]).group(1))
    assert hold >= seg["frames"] / 30 and "last frame held" in seg["warn"][0]
    edl["shots"][0]["dur"] = 1.0
    assert "tpad=stop_mode=clone:stop_duration=5,scale" in segment(edl, tmp_path)[0]["graph"]


def test_missing_frames_are_a_clear_error(tmp_path):
    edl = shots_edl([{"source": {"pattern": "nope/f_%05d.jpg", "fps": 100}, "dur": 1.0}])
    with pytest.raises(EdlError, match="no frames match"):
        segment(edl, tmp_path)
    edl["shots"][0]["source"] = {"pattern": "nope/f.jpg", "fps": 100}
    with pytest.raises(EdlError, match="needs a %0Nd field"):
        segment(edl, tmp_path)


def test_a_film_folder_source_reads_its_film_json(tmp_path):
    frames(tmp_path / "V05", 200, "V05_{:05d}.png")
    (tmp_path / "V05" / "film.json").write_text(json.dumps({"fps": 100, "format": "png8", "naming": "V05_<n>",
                                                            "take_t0": 12.0, "take_t1": 14.0}), encoding="utf-8")
    edl = shots_edl([{"source": {"film": "V05"}, "in": 0.5, "dur": 1.0}])
    seg, _, _ = segment(edl, tmp_path)
    assert str(tmp_path / "V05" / "V05_%05d.png") in seg["args"]
    assert seg["args"][seg["args"].index("-start_number") + 1] == "50"


def test_the_cache_key_changes_when_an_input_frame_changes(tmp_path):
    frames(tmp_path / "f", 200)
    edl = shots_edl([{"source": {"pattern": "f/f_%05d.jpg", "fps": 100}, "dur": 1.0}])
    a = segment(edl, tmp_path)[0]["out"]
    (tmp_path / "f" / "f_00010.jpg").write_bytes(b"longer")
    b = segment(edl, tmp_path)[0]["out"]
    assert a != b and a.parent == b.parent == tmp_path / "work" / "seg"


def test_the_cache_key_changes_when_the_recipe_of_its_lut_changes(tmp_path, monkeypatch):
    frames(tmp_path / "f", 200)
    edl = shots_edl([{"source": {"pattern": "f/f_%05d.jpg", "fps": 100}, "dur": 1.0}])
    seg, ctx, _ = segment(edl, tmp_path)
    assert ctx.luts == {"lhr_golden"}
    recipes = dict(luts.LUTS)
    monkeypatch.setattr(luts, "LUTS", recipes)
    recipes["lhr_night"] = {**recipes["lhr_night"], "test_only": 1}
    assert segment(edl, tmp_path)[0]["out"] == seg["out"]
    recipes["lhr_golden"] = {**recipes["lhr_golden"], "test_only": 1}
    assert segment(edl, tmp_path)[0]["out"] != seg["out"]


class FakeProc:
    returncode = 0

    def communicate(self):
        return b"", b""


def ram_game(monkeypatch, free, running=0):
    sleeps = []
    monkeypatch.setattr(render, "free_ram_gb", free)
    monkeypatch.setattr(render.time, "sleep", sleeps.append)
    monkeypatch.setattr(render.subprocess, "Popen", lambda *a, **kw: FakeProc())
    monkeypatch.setattr(render, "_running", running)
    return sleeps


def test_a_render_with_no_job_running_stops_when_the_ram_stays_short(monkeypatch):
    sleeps = ram_game(monkeypatch, lambda: 1.0)
    with pytest.raises(RuntimeError, match="s00: 1.0 GB RAM free after 3 s with no job running.*--ram-floor"):
        render.run_ffmpeg(["ffmpeg"], ".", "s00", wait_s=3)
    assert sleeps == [1.0] * 3 and render._running == 0


def test_a_render_waits_for_ram_as_long_as_one_of_its_jobs_runs(monkeypatch):
    reads = []

    def free():
        reads.append(1)
        return 1.0 if len(reads) < 20 else 9.0

    sleeps = ram_game(monkeypatch, free, running=1)
    assert render.run_ffmpeg(["ffmpeg"], ".", "s01", wait_s=3) >= 0
    assert sleeps.count(1.0) > 3 and render._running == 1


def test_mem_available_reads_proc_meminfo_in_gb(tmp_path):
    info = tmp_path / "meminfo"
    info.write_text("MemTotal: 65536000 kB\nMemFree: 4750000 kB\nMemAvailable: 20132659 kB\n", encoding="ascii")
    assert render.mem_available_gb(info) == pytest.approx(20132659 / 2**20)
    (tmp_path / "old").write_text("MemTotal: 65536000 kB\nMemFree: 4750000 kB\n", encoding="ascii")
    assert render.mem_available_gb(tmp_path / "old") is None
    assert render.mem_available_gb(tmp_path / "missing") is None


def test_free_ram_on_linux_counts_the_page_cache(monkeypatch):
    monkeypatch.setattr(render.os, "name", "posix")
    monkeypatch.setattr(render, "mem_available_gb", lambda: 19.2)
    assert render.free_ram_gb() == 19.2


def color_segments(tmp_path, n=1):
    edl = shots_edl([{"source": {"color": "#000000"}, "dur": 1.0}] * n)
    pl = plan.build(edl, tmp_path, 30)
    ctx = graph.Ctx(edl, tmp_path, False, 30, tmp_path / "work")
    return [graph.build_segment(s, i, ctx) for i, s in enumerate(pl["shots"])], ctx


def test_a_shot_clip_encodes_to_a_staging_file_of_its_own_process(tmp_path, monkeypatch):
    segs, ctx = color_segments(tmp_path)
    other = segs[0]["out"].with_suffix(".99999999.part.mp4")
    other.write_bytes(b"other render")
    staged = []
    monkeypatch.setattr(render, "run_ffmpeg", lambda args, *a: staged.append(Path(args[-1])) or write_output(args))
    assert list(render.render_segments(segs, ctx, 1)) == [("s00", 1.0, False)]
    assert staged == [segs[0]["out"].with_suffix(f".{os.getpid()}.part.mp4")] and not staged[0].exists()
    assert segs[0]["out"].read_bytes() == b"clip" and other.read_bytes() == b"other render"


def test_a_failed_encode_removes_only_its_own_staging_file(tmp_path, monkeypatch):
    segs, ctx = color_segments(tmp_path)
    other = segs[0]["out"].with_suffix(".99999999.part.mp4")
    other.write_bytes(b"other render")

    def fail(args, *a):
        write_output(args)
        raise RuntimeError("ffmpeg failed for s00 (exit 1)")

    monkeypatch.setattr(render, "run_ffmpeg", fail)
    with pytest.raises(RuntimeError, match="ffmpeg failed for s00"):
        list(render.render_segments(segs, ctx, 1))
    assert [f.name for f in (ctx.work / "seg").glob("*.part.mp4")] == [other.name]
    assert not segs[0]["out"].exists()


def test_the_no_music_graph_and_the_review_log_are_named_per_render(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(render, "run_ffmpeg", lambda args, *a: calls.append(args) or 1.0)
    monkeypatch.setattr(render.subprocess, "run", lambda *a, **kw: types.SimpleNamespace(stdout="10.0\n"))
    gfiles = []
    for at in (0.0, 1.0):
        edl = shots_edl([{"source": {"color": "#000000"}, "dur": 2.0}], sfx=[{"file": "b.wav", "at": at}])
        pl, ctx, _ = plan_and_ctx(edl, tmp_path)
        render.remux_nomusic(edl, pl, ctx, tmp_path / "v.mp4", tmp_path / f"v{at}_nomusic.mp4")
        gfiles.append(graph_file(calls[-1]))
    assert gfiles[0] != gfiles[1] and gfiles[0].parent == ctx.work
    assert "adelay=0:all=1" in gfiles[0].read_text(encoding="utf-8")
    assert "adelay=1000:all=1" in gfiles[1].read_text(encoding="utf-8")
    calls.clear()
    for name in ("a", "b"):
        render.review_copy(tmp_path / "v.mp4", tmp_path / f"{name}_review720.mp4", ctx)
    logs = [c[c.index("-passlogfile") + 1] for c in calls]
    assert logs[0] == logs[1] != logs[2] == logs[3] and Path(logs[0]).parent == ctx.work


def test_a_graph_file_is_published_whole_and_a_file_with_its_text_stays(tmp_path, monkeypatch):
    path = tmp_path / "a_0123.graph.txt"
    moves = []
    real = graph.os.replace
    monkeypatch.setattr(graph.os, "replace", lambda a, b: moves.append(Path(a).name) or real(a, b))
    assert graph.publish_graph(path, "x;\n") == path and path.read_text(encoding="utf-8") == "x;\n"
    assert moves == [f"a_0123.{os.getpid()}.part.graph.txt"]
    graph.publish_graph(path, "x;\n")
    assert len(moves) == 1
    graph.publish_graph(path, "y;\n")
    assert len(moves) == 2 and path.read_text(encoding="utf-8") == "y;\n"
    assert [f.name for f in tmp_path.iterdir()] == ["a_0123.graph.txt"]


@pytest.mark.parametrize("theirs, refused", [("x;\n", False), ("z;\n", True)])
def test_a_graph_file_that_another_render_holds_open_must_have_the_same_text(theirs, refused, tmp_path, monkeypatch):
    path = tmp_path / "a_0123.graph.txt"

    def held(src, dst):
        Path(dst).write_text(theirs, encoding="utf-8")
        raise PermissionError("in use")

    monkeypatch.setattr(graph.os, "replace", held)
    if refused:
        with pytest.raises(PermissionError):
            graph.publish_graph(path, "x;\n")
    else:
        assert graph.publish_graph(path, "x;\n") == path
    assert [f.name for f in tmp_path.iterdir()] == ["a_0123.graph.txt"]


def test_a_shot_clip_graph_is_published_whole(tmp_path, monkeypatch):
    segs, ctx = color_segments(tmp_path)
    published = []
    monkeypatch.setattr(render, "publish_graph", lambda p, t: published.append((p, t)) or graph.publish_graph(p, t))
    monkeypatch.setattr(render, "run_ffmpeg", lambda args, *a: write_output(args))
    list(render.render_segments(segs, ctx, 1))
    assert published == [(segs[0]["gfile"], segs[0]["graph"])]
    assert segs[0]["gfile"].read_text(encoding="utf-8") == segs[0]["graph"]


def review_logs(tmp_path, monkeypatch, fail=False):
    calls = []

    def fake(args, *a):
        calls.append(args)
        base = args[args.index("-passlogfile") + 1]
        Path(base + "-0.log").write_text("log", encoding="ascii")
        Path(base + "-0.log.mbtree").write_bytes(b"tree")
        if fail:
            raise RuntimeError("ffmpeg failed for review pass 1 (exit 1)")
        return 1.0

    monkeypatch.setattr(render, "run_ffmpeg", fake)
    monkeypatch.setattr(render.subprocess, "run", lambda *a, **kw: types.SimpleNamespace(stdout="10.0\n"))
    _, ctx, _ = plan_and_ctx(shots_edl([{"source": {"color": "#000000"}, "dur": 2.0}]), tmp_path)
    ctx.work.mkdir(parents=True, exist_ok=True)
    return calls, ctx


def test_two_renders_of_one_review_copy_get_their_own_pass_log_and_remove_it(tmp_path, monkeypatch):
    calls, ctx = review_logs(tmp_path, monkeypatch)
    for pid in (101, 202):
        monkeypatch.setattr(render.os, "getpid", lambda pid=pid: pid)
        render.review_copy(tmp_path / "v.mp4", tmp_path / "v_review720.mp4", ctx)
    logs = [c[c.index("-passlogfile") + 1] for c in calls]
    assert logs[0] == logs[1] != logs[2] == logs[3]
    assert logs[0].endswith("_101") and logs[2].endswith("_202")
    assert not list(ctx.work.glob("review2pass_*"))


def test_a_failed_review_pass_removes_its_pass_log(tmp_path, monkeypatch):
    calls, ctx = review_logs(tmp_path, monkeypatch, fail=True)
    with pytest.raises(RuntimeError, match="review pass 1"):
        render.review_copy(tmp_path / "v.mp4", tmp_path / "v_review720.mp4", ctx)
    assert len(calls) == 1 and not list(ctx.work.glob("review2pass_*"))


# Footage lookup


def film(folder, n, **fj):
    frames(folder, n)
    (folder / "film.json").write_text(json.dumps({"fps": 100, **fj}), encoding="utf-8")
    return folder


def test_film_source_reads_the_naming_and_the_window(tmp_path):
    d = film(tmp_path / "V01", 3, take_t0=5.0)
    src, t0 = footage.film_source(d, json.loads((d / "film.json").read_text()))
    assert src == {"pattern": str(d / "f_%05d.jpg"), "fps": 100.0, "start_number": 0} and t0 == 5.0
    src, t0 = footage.film_source(tmp_path / "G02", {"fps": 50, "log_t0": 2.0})
    assert src["pattern"].endswith("G02_%05d.jpg") and t0 == 2.0


def test_find_film_takes_the_first_complete_folder_that_covers_the_cut(tmp_path):
    film(tmp_path / "final" / "V03", 150, take_t0=10.0, take_t1=12.0)
    film(tmp_path / "draft" / "V03", 200, take_t0=10.0, take_t1=12.0)
    film(tmp_path / "film_bad_1" / "V03", 200, take_t0=10.0, take_t1=12.0)
    roots = [tmp_path / "film_bad_1", tmp_path / "final", tmp_path / "draft"]
    notes = []
    d, _, _, t0 = footage.find_film("V03", 10.5, 11.5, roots, notes)
    assert d == tmp_path / "draft" / "V03" and t0 == 10.0
    assert notes == [f"V03: {tmp_path / 'final' / 'V03'} has 150 of 200 frames: not complete"]
    notes = []
    assert footage.find_film("V03", 9.0, 11.0, roots[2:], notes)[0] is None
    assert "the cut needs 9.00-11.00" in notes[0]


def test_find_film_rejects_a_folder_one_frame_short(tmp_path):
    film(tmp_path / "a" / "V03", 199, frames=200, take_t0=10.0, take_t1=12.0)
    film(tmp_path / "b" / "V03", 200, frames=200, take_t0=10.0, take_t1=12.0)
    film(tmp_path / "c" / "V03", 19, take_t0=0.1, take_t1=0.3)
    notes = []
    assert footage.find_film("V03", 10.5, 11.5, [tmp_path / "a", tmp_path / "b"], notes)[0] == tmp_path / "b" / "V03"
    assert notes == [f"V03: {tmp_path / 'a' / 'V03'} has 199 of 200 frames: not complete"]
    assert footage.find_film("V03", 0.1, 0.3, [tmp_path / "c"], notes)[0] is None
    assert notes[-1] == f"V03: {tmp_path / 'c' / 'V03'} has 19 of 20 frames: not complete"


# Assembly and audio


def plan_and_ctx(edl, tmp_path, fps=30):
    pl = plan.build(edl, tmp_path, fps)
    ctx = graph.Ctx(edl, tmp_path, False, fps, tmp_path / "work")
    segs = [graph.build_segment(s, i, ctx) for i, s in enumerate(pl["shots"])]
    return pl, ctx, segs


def test_the_assembly_starts_each_crossfade_just_before_its_frame(tmp_path):
    edl = shots_edl([{"source": {"color": "#000000"}, "dur": 2.0},
                     {"source": {"color": "#FFFFFF"}, "dur": 2.0, "transition": "fade"},
                     {"source": {"color": "#000000"}, "dur": 2.0, "transition": {"type": "whip", "dir": "up"}},
                     {"source": {"color": "#FFFFFF"}, "dur": 2.0, "transition": "dip"}],
                    output={"fps": 30, "fade_in": 0.5, "fade_out": 1.0})
    pl, ctx, segs = plan_and_ctx(edl, tmp_path)
    args = graph.build_assembly(edl, pl, segs, ctx, tmp_path / "x.mp4")
    g = graph_file(args).read_text(encoding="utf-8")
    assert "xfade=transition=fade:duration=0.533333:offset=1.733233[c1]" in g
    assert "xfade=transition=slideup:duration=0.266667:offset=3.866567" in g
    assert g.count("dblur=angle=90") == 3 and "radius=60.0" in g and "radius=24.0" in g
    assert "[c2][v3]concat=n=2:v=1:a=0[c3]" in g
    assert "fade=t=in:st=0:d=0.5000,fade=t=out:st=7.0000:d=1.0000,format=yuv420p[vout]" in g
    assert_wired(g, outputs=("vout", "aout"))
    assert args[args.index("-frames:v") + 1] == "240" and "anullsrc" in g


def test_two_renders_in_one_work_dir_get_their_own_assembly_graph(tmp_path):
    shots = [{"source": {"color": "#000000"}, "dur": 2.0}, {"source": {"color": "#FFFFFF"}, "dur": 2.0}]
    files = []
    for tr in ("cut", "fade", "cut"):
        edl = shots_edl([shots[0], {**shots[1], "transition": tr}])
        pl, ctx, segs = plan_and_ctx(edl, tmp_path)
        files.append(graph_file(graph.build_assembly(edl, pl, segs, ctx, tmp_path / "x.mp4")))
    assert files[0] != files[1] and files[0] == files[2] and files[0].parent == tmp_path / "work"
    assert "xfade" not in files[0].read_text(encoding="utf-8") and "xfade" in files[1].read_text(encoding="utf-8")


def test_a_bad_whip_direction_is_a_clear_error(tmp_path):
    edl = shots_edl([{"source": {"color": "#000000"}, "dur": 2.0},
                     {"source": {"color": "#000000"}, "dur": 2.0, "transition": {"type": "whip", "dir": "sideways"}}])
    pl, ctx, segs = plan_and_ctx(edl, tmp_path)
    with pytest.raises(EdlError, match="whip dir 'sideways'"):
        graph.build_assembly(edl, pl, segs, ctx, tmp_path / "x.mp4")


def test_the_audio_mix_times_the_effects_and_ducks_the_music(tmp_path):
    edl = shots_edl([{"id": "a", "source": {"color": "#000000"}, "dur": 2.0},
                     {"id": "go", "source": {"color": "#000000"}, "dur": 2.0}],
                    beats={"bpm": 120}, music={"file": "m.wav", "start": -0.5, "gain_points": [[0, -8], [1, 0]]},
                    sfx=[{"file": "b.wav", "shot": "go", "at": 0.1, "duck_db": -6, "duck_len": 1.0},
                         {"file": "c.wav", "bar": 2, "in": 0.5, "dur": 1.0, "fade_out": 0.25}])
    pl, ctx, _ = plan_and_ctx(edl, tmp_path)
    inputs, g = graph.build_audio(edl, pl, ctx, 4)
    text = ";".join(g)
    assert inputs == ["-i", str(tmp_path / "m.wav"), "-i", str(tmp_path / "b.wav"), "-i", str(tmp_path / "c.wav")]
    assert "adelay=500:all=1" in g[0] and "volume='pow(10,(-8.000+8.000000*clip(t-0.0000,0,1.0000))/20)'" in g[0]
    assert "(1-0.4988*clip(min((t-2.100)/0.06,(3.100-t)/0.06),0,1))" in g[0]
    assert "adelay=2100:all=1" in g[1] and "atrim=start=0.5000" in g[2] and "adelay=2500:all=1" in g[2]
    assert "afade=t=out:st=0.7500:d=0.2500" in g[2]
    assert text.endswith("amix=inputs=3:duration=longest:dropout_transition=0:normalize=0,apad,atrim=end=4.0000,"
                         "alimiter=limit=0.891:level=false:latency=true[aout]")
    nomusic, gn = graph.build_audio(edl, pl, ctx, 1, with_music=False)
    assert len(nomusic) == 4 and "[1:a]" in gn[0]


@pytest.mark.parametrize("sfx, message", [({"file": "a.wav", "shot": "zz"}, "shot 'zz' is not in the EDL"),
                                          ({"file": "a.wav", "beat": 4}, "need a beat grid"),
                                          ({"at": 1.0}, "give a file")])
def test_bad_effects_are_clear_errors(sfx, message, tmp_path):
    edl = shots_edl([{"source": {"color": "#000000"}, "dur": 2.0}], sfx=[sfx])
    pl, ctx, _ = plan_and_ctx(edl, tmp_path)
    with pytest.raises(EdlError, match=message):
        graph.build_audio(edl, pl, ctx, 1)


# Checks of a render


def test_cut_rows_find_a_hard_cut_and_the_centre_of_a_dip(tmp_path):
    edl = shots_edl([{"source": {"color": "#000000"}, "dur": 1.0}, {"source": {"color": "#000000"}, "dur": 1.0},
                     {"source": {"color": "#000000"}, "dur": 1.0, "transition": {"type": "dip", "dur": 0.2}},
                     {"source": {"color": "#000000"}, "dur": 1.0, "transition": "fade"}], beats={"bpm": 120})
    pl = plan.build(edl, tmp_path, 30)
    diff = np.full(120, 1.0)
    diff[31] = 9.0
    luma = np.full(120, 100.0)
    luma[57:63] = 0.0
    rows = check.cut_rows(pl, diff, luma, out_grid=np.array([1.002, 2.0]))
    assert rows[0]["detected"] == "1.033" and rows[0]["d_frames"] == "+1 x9"
    assert rows[0]["audio_beat"] == "1.002" and rows[0]["audio_d_ms"] == "-2"
    assert rows[1]["detected"] == "1.983" and rows[1]["d_frames"] == "+0.0 L0"
    assert rows[2]["detected"] == "(blend)" and rows[0]["bar_beat"] == "1.3"
    diff[31] = 1.5
    assert check.cut_rows(pl, diff, luma)[0]["detected"].startswith("weak")


def test_cut_rows_report_cuts_past_the_end_of_the_render_as_unavailable(tmp_path):
    edl = shots_edl([{"source": {"color": "#000000"}, "dur": 1.0}, {"source": {"color": "#000000"}, "dur": 1.0},
                     {"source": {"color": "#000000"}, "dur": 1.0, "transition": {"type": "dip", "dur": 0.2}},
                     {"source": {"color": "#000000"}, "dur": 1.0, "transition": "fade"}], beats={"bpm": 120})
    pl = plan.build(edl, tmp_path, 30)
    diff, luma = np.full(45, 1.0), np.full(45, 100.0)
    diff[31] = 9.0
    rows = check.cut_rows(pl, diff, luma)
    assert [r["detected"] for r in rows] == ["1.033", "unavailable", "(blend)"] and rows[1]["d_frames"] == ""
    assert [r["detected"] for r in check.cut_rows(pl, diff[:30], luma[:30])] == ["unavailable"] * 2 + ["(blend)"]


def test_the_contact_sheet_shows_both_pairs_of_two_adjacent_cuts(tmp_path, monkeypatch):
    from PIL import Image

    pl = plan.build(shots_edl([{"dur": 1 / 30}, {"dur": 1 / 30}, {"dur": 1.0}]), tmp_path, 30)
    assert pl["cuts"] == [0, 1, 2, 32]
    colours = {0: (255, 0, 0), 1: (0, 255, 0), 2: (0, 0, 255)}
    n_frames = [32]

    def extract(cmd, **kw):
        picked = sorted({int(n) for n in re.findall(r"eq\(n\\,(\d+)\)", cmd[cmd.index("-vf") + 1])})
        for j, n in enumerate((n for n in picked if n < n_frames[0]), 1):
            Image.new("RGB", (480, 270), colours[n]).save(cmd[-1].replace("%03d", f"{j:03d}"))

    def no_beats(path):
        raise beats.BeatsError("the audio has no onsets")

    monkeypatch.setattr(check.subprocess, "run", extract)
    monkeypatch.setattr(check.beats, "analyze_file", no_beats)
    monkeypatch.setattr(check, "detect_cuts", lambda v: (np.ones(32), np.full(32, 100.0)))

    def tiles():
        out = io.StringIO()
        check.check(pl, tmp_path / "x.mp4", tmp_path / "check", out)
        with Image.open(tmp_path / "check" / "x_cuts.jpg") as sheet:
            assert sheet.size == (4 * 384, 216 + 22)
            px = [sheet.convert("RGB").getpixel((x * 384 + 192, 22 + 108)) for x in range(4)]
        return out.getvalue(), [int(np.argmax(p)) if max(p) > 128 else None for p in px]

    text, got = tiles()
    assert got == [0, 1, 1, 2] and "beat estimation on the output failed: the audio has no onsets" in text
    assert not (tmp_path / "check" / "_frames").exists()
    n_frames[0] = 2
    assert tiles()[1] == [0, 1, 1, None]


def test_flicker_stats_measure_the_odd_even_sky_alternation():
    sky = np.full((40, 10, 20), 150.0)
    flat = check.flicker_stats(sky)
    assert flat["odd_even"] == 0.0 and flat["frames"] == 36 and flat["sky_px"] == 1.0
    flick = sky + 2.0 * ((-1.0) ** np.arange(40))[:, None, None]
    assert check.flicker_stats(flick)["odd_even"] == pytest.approx(4.0)
    ramp = sky + np.arange(40)[:, None, None] * 0.5
    assert check.flicker_stats(ramp)["odd_even"] == 0.0
    cloudy = flick.copy()
    cloudy[10:20] = 50.0
    assert check.flicker_stats(cloudy)["odd_even"] == pytest.approx(4.0)


def test_flicker_stats_do_not_copy_the_shot_to_float():
    frames = np.random.default_rng(0).integers(0, 256, (200, 100, 200), dtype=np.uint8)
    as_float = check.flicker_stats(frames.astype(float))
    tracemalloc.start()
    try:
        stats = check.flicker_stats(frames)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < frames.nbytes / 4 and stats == as_float


def test_flicker_stats_keep_the_frame_parity_across_a_one_frame_gap():
    gap = np.full((40, 10, 20), 150.0) + 2.0 * ((-1.0) ** np.arange(40))[:, None, None]
    gap[20] = 50.0
    assert check.flicker_stats(gap)["odd_even"] == pytest.approx(4.0)


def test_unmeasured_sky_values_are_null_and_print_as_unavailable(tmp_path, monkeypatch):
    dark = check.flicker_stats(np.full((20, 10, 20), 50.0))
    assert dark == {"frames": 16, "sky_px": 0.0, "sky_y": None, "odd_even": None, "median_abs_e": None}
    assert check.flicker_stats(np.full((4, 10, 20), 150.0))["sky_px"] is None
    (tmp_path / "v.plan.json").write_text(json.dumps({"shots": [{"id": "a", "start_frame": 0, "end_frame": 20}]}),
                                          encoding="utf-8")
    raw = np.full((20, 15, 20), 50, np.uint8).tobytes()
    monkeypatch.setattr(check.subprocess, "run", lambda *a, **kw: types.SimpleNamespace(stdout=raw))
    out = io.StringIO()
    assert cli.main(["sky", str(tmp_path / "v.mp4"), "--shots", "a", "--width", "20", "--height", "100"],
                    stdout=out) == 0
    text = (tmp_path / "check" / "v_sky.json").read_text(encoding="utf-8")
    assert "NaN" not in text and json.loads(text)["a"]["odd_even"] is None
    assert ("a: sky Y unavailable (0% of the band)  odd/even unavailable  median |e| unavailable  (16 frames)"
            in out.getvalue())


# CLI and the example EDL


def test_the_example_edl_plans_on_the_beat_with_no_assets(tmp_path):
    out = io.StringIO()
    assert cli.main(["render", str(EXAMPLE), "--plan", "-o", str(tmp_path / "ex.mp4")], stdout=out) == 0
    data = json.loads((tmp_path / "ex.plan.json").read_text(encoding="utf-8"))
    assert data["frames"] == 480 and [s["start"] for s in data["shots"]] == [0.0, 4.0, 6.5, 9.5, 11.5, 14.0]
    assert all(s["song_bar"].endswith((".1", ".2", ".3", ".4")) for s in data["shots"])
    assert "end 16.000 s, 480 frames" in out.getvalue()


def test_the_example_edl_builds_every_graph(tmp_path):
    edl, path = edl_mod.load(EXAMPLE)
    assert edl["music"]["file"].startswith("../../../out/")
    pl = plan.build(edl, path.parent, 30)
    ctx = graph.Ctx(edl, path.parent, False, 30, tmp_path / "work")
    segs = [graph.build_segment(s, i, ctx) for i, s in enumerate(pl["shots"])]
    for sg in segs:
        assert_wired(sg["graph"], outputs=("vout",))
    args = graph.build_assembly(edl, pl, segs, ctx, tmp_path / "ex.mp4")
    assert_wired(graph_file(args).read_text(encoding="utf-8"), outputs=("vout", "aout"))
    assert ctx.luts == {"lhr_golden"}
    assert str(paths.SIMULATION / "out" / "beamng" / "media" / "placeholder" / "buzzer.wav") in [
        str(type(path)(a).resolve()) for a in graph.build_audio(edl, pl, ctx, 0)[0] if a != "-i"]


def test_a_bad_edl_exits_2_with_the_reason(tmp_path, capsys):
    p = tmp_path / "e.yaml"
    p.write_text(yaml.safe_dump({"shots": [{"dur": 1}, {"dur": 1, "transition": "spin"}]}), encoding="utf-8")
    assert cli.main(["render", str(p), "--plan", "-o", str(tmp_path / "x.mp4")], stdout=io.StringIO()) == 2
    assert "python -m beamng.media.edit render: shot s01: unknown transition 'spin'" in capsys.readouterr().err


def test_a_bad_effect_stops_the_render_before_any_clip_renders(tmp_path, capsys, monkeypatch):
    def no_ffmpeg(*a, **kw):
        raise AssertionError("ffmpeg ran")

    monkeypatch.setattr(cli.render, "run_ffmpeg", no_ffmpeg)
    p = tmp_path / "e.yaml"
    p.write_text(yaml.safe_dump({"work_dir": "w", "grade": "title", "shots": [{"source": {"color": "#000000"},
                                                                            "dur": 1}],
                                 "sfx": [{"file": "a.wav", "shot": "zz"}]}), encoding="utf-8")
    assert cli.main(["render", str(p), "-o", str(tmp_path / "x.mp4")], stdout=io.StringIO()) == 2
    assert "shot 'zz' is not in the EDL" in capsys.readouterr().err
    assert not list((tmp_path / "w" / "seg").iterdir())


def test_prune_keeps_the_graph_and_staging_files_of_other_renders(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.render, "run_ffmpeg", write_output)
    p = tmp_path / "e.yaml"
    p.write_text(yaml.safe_dump({"work_dir": "w", "grade": "title",
                                 "shots": [{"source": {"color": "#000000"}, "dur": 1}]}), encoding="utf-8")
    seg = tmp_path / "w" / "seg"
    seg.mkdir(parents=True)
    stale = ["01_old_0123.mp4", "01_old_4567.graph.txt", "01_old_89ab.4242.part.mp4"]
    for name in stale:
        (seg / name).write_bytes(b"x")
    out = io.StringIO()
    assert cli.main(["render", str(p), "-o", str(tmp_path / "x.mp4"), "--prune"], stdout=out) == 0
    left = {f.name for f in seg.iterdir()}
    assert stale[0] not in left and set(stale[1:]) <= left and "pruned 1 stale cache files" in out.getvalue()
    assert {f.suffix for f in seg.glob("00_s00_*")} == {".mp4", ".txt"}


@pytest.mark.parametrize("argv, message", [
    (["beats", "a.wav", "--offset", "0.3"], "--offset needs --bpm"),
    (["beats", "a.wav", "--bpm", "0"], "--bpm must be positive"),
    (["beats", "a.wav", "--min-bpm", "190"], "--min-bpm must be below --max-bpm"),
    (["render", "e.yaml", "--jobs", "0"], "--jobs must be 1 or more"),
    (["splice", "s.wav", "g.json", "--out-bar", "3"], "--in-bar"),
])
def test_cli_rejects_bad_options(argv, message, capsys):
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert message in capsys.readouterr().err


def test_cli_defaults_write_under_the_repo_out_folder():
    assert cli.parse_args(["placeholders"]).out == paths.SIMULATION / "out" / "beamng" / "media" / "placeholder"
    args = cli.parse_args(["splice", "s.wav", "g.json", "--out-bar", "3", "--in-bar", "5"])
    assert args.outdir == paths.SIMULATION / "out" / "beamng" / "media" / "edit" / "music"
    assert cli.parse_args(["sky", "v.mp4", "--shots", "V05,V06"]).shots == ["V05", "V06"]
