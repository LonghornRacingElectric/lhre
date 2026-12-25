import io
import re

import numpy as np
import pytest

from beamng.media.finish import chains, cli, luts

NEUTRAL = dict(curve=[(0.0, 0.0), (1.0, 1.0)], tint=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)], tint_cmax=0.06,
               sat=1.0, sat_c=(0.02, 0.07), hi_desat=(0.86, 1.0, 0.0), lo_desat=(0.02, 0.10, 0.0),
               protect=[], protect_c=(0.04, 0.08))


def links(graph):  # copy-ok: pre-existing when the slop gate went on
    made, used = [], []
    for seg in graph.replace("\n", "").split(";"):
        seg = seg.strip()
        lead = re.match(r"((?:\[[^\]]+\])*)", seg).group(1)
        trail = re.search(r"((?:\[[^\]]+\])*)$", seg).group(1)
        used += re.findall(r"\[([^\]]+)\]", lead)
        made += re.findall(r"\[([^\]]+)\]", trail)
    return made, used


def assert_wired(graph, inputs=("0:v",), outputs=("out",)):
    made, used = links(graph)
    assert len(made) == len(set(made)), f"a label is made twice: {sorted(made)}"
    assert sorted(used) == sorted([m for m in made if m not in outputs] + list(inputs))


def oklab(hx_or_rgb):
    rgb = luts.hex_rgb(hx_or_rgb) if isinstance(hx_or_rgb, str) else np.asarray(hx_or_rgb, float)
    return luts.to_oklab(luts.srgb_dec(rgb))


# Chains


@pytest.mark.parametrize("preset", list(chains.PRESETS))
def test_every_preset_is_one_wired_fragment(preset, tmp_path):
    assert_wired(f"[0:v]{chains.chain(preset, lut_dir=tmp_path)}[out]")


def test_the_course_chain_runs_lut_sharpen_glow_vignette_grain_in_that_order(tmp_path):
    c = chains.chain("course", 1920, 1080, lut_dir=tmp_path)
    steps = ["format=gbrp", "lut3d=file=", "cas=strength=0.30", "blend=all_mode=screen:all_opacity=0.140",
             "vignette=angle=0.250", "noise=c0s=13:c0f=t:c0_seed=1", "gblur=sigma=0.65:planes=1"]
    at = [c.index(s) for s in steps]
    assert at == sorted(at)
    assert c.endswith("format=gbrp")
    assert "lhr_golden.cube" in c and "interp=tetrahedral" in c


def test_sharpen_comes_before_the_grain_so_the_grain_is_never_sharpened(tmp_path):
    for preset in ("course", "garage_night", "gopro"):
        c = chains.chain(preset, lut_dir=tmp_path)
        assert c.index("cas=") < c.index("noise=")
        assert c.count("cas=") == 1


def test_a_preset_used_twice_in_one_graph_needs_and_gets_its_own_tags(tmp_path):
    a = chains.chain("course", lut_dir=tmp_path, tag="fx0", seed=1)
    b = chains.chain("course", lut_dir=tmp_path, tag="fx1", seed=2)
    graph = f"[0:v]split=2[s0][s1];[s0]{a}[o0];[s1]{b}[o1]"
    assert_wired(graph, outputs=("o0", "o1"))
    assert set(links(a)[0]).isdisjoint(links(b)[0])
    assert "c0_seed=1" in a and "c0_seed=2" in b
    same = f"[0:v]split=2[s0][s1];[s0]{a}[o0];[s1]{a}[o1]"
    made, _ = links(same)
    assert len(made) > len(set(made))


def test_sizes_scale_with_the_frame_height(tmp_path):
    full = chains.chain("course", 1920, 1080, lut_dir=tmp_path)
    uhd = chains.chain("course", 3840, 2160, lut_dir=tmp_path)
    draft = chains.chain("course", 960, 540, lut_dir=tmp_path)
    assert "scale=480:270:flags=area" in full and "gblur=sigma=2.00[" in full and "gblur=sigma=12.00[" in full
    assert "scale=960:540:flags=area" in uhd and "gblur=sigma=24.00[" in uhd and "gblur=sigma=1.30:planes" in uhd
    assert "scale=240:134:flags=area" in draft and "scale=960:540:flags=bicubic" in draft


def test_the_glow_knee_keeps_values_under_the_threshold_at_zero(tmp_path):
    c = chains.chain("course", lut_dir=tmp_path)
    t = int(round(0.78 * 255))
    assert f"if(gt(val,{t}),pow((val-{t})/{255 - t},2)*255,0)" in c


def test_the_title_preset_has_no_lut_so_brand_colours_stay_exact(tmp_path):
    assert chains.grade("title", tmp_path) == "null"
    c = chains.chain("title", lut_dir=tmp_path)
    assert "lut3d" not in c and "cas=" not in c and "all_mode=screen" not in c
    assert "vignette=angle=0.250" in c and "noise=c0s=11" in c
    assert chains.chain("course", lut_dir=tmp_path, lut=False, texture=False) == "format=gbrp"
    assert chains.chain("course", lut_dir=tmp_path, texture=False).startswith("format=gbrp,lut3d=")


def test_the_gopro_ca_magnifies_red_and_shrinks_blue_by_0_12_percent(tmp_path):
    c = chains.chain("gopro", 1920, 1080, lut_dir=tmp_path)
    assert "scale=1922:1082:flags=bicubic,crop=1920:1080,setsar=1" in c
    assert "scale=1918:1078:flags=bicubic,pad=1920:1080" in c
    assert "fillborders=left=1:right=1:top=1:bottom=1" in c
    assert "mergeplanes" not in chains.chain("course", lut_dir=tmp_path)


def test_ff_path_quotes_and_escapes_a_colon(tmp_path):
    s = chains.ff_path(tmp_path / "a:b.cube")
    assert s.startswith("'") and s.endswith("'")
    assert "a\\:b.cube" in s and "\\\\" not in s and s.count("\\") == s.count(":")


def ff_token(s, seps):
    # One level of ffmpeg's av_get_token: '...' is literal, a backslash escapes the next character, seps end it.
    out, i, quoted = [], 0, False
    while i < len(s):
        c = s[i]
        if quoted:
            if c == "'":
                quoted = False
            else:
                out.append(c)
        elif c == "'":
            quoted = True
        elif c == "\\":
            i += 1
            out.append(s[i])
        elif c in seps:
            break
        else:
            out.append(c)
        i += 1
    return "".join(out), s[i + 1:]


def test_ff_path_escapes_an_apostrophe_at_both_ffmpeg_levels(tmp_path):
    lut_dir = tmp_path / "Jo's renders"
    want = str((lut_dir / "lhr_golden.cube").resolve()).replace("\\", "/")
    g = chains.grade("course", lut_dir)
    args, rest = ff_token(g[len("lut3d="):], "[],;")
    assert rest == "" and args.startswith("file=")
    value, rest = ff_token(args[len("file="):], ":")
    assert (value, rest) == (want, "interp=tetrahedral")
    s = chains.ff_path(lut_dir / "ab:c.cube")
    assert ff_token(ff_token(s, "[],;")[0], ":")[0].endswith("/Jo's renders/ab:c.cube")


def test_an_unknown_preset_names_the_presets():
    with pytest.raises(ValueError, match="course, garage_night, gopro, title"):
        chains.chain("golden")


def test_a_preset_can_be_a_settings_dict(tmp_path):
    p = dict(chains.PRESETS["garage_night"], glow=(0.85, 0.08, (1.0, 0.72, 0.5)))
    c = chains.chain(p, lut_dir=tmp_path)
    assert "all_opacity=0.080" in c and "lhr_night.cube" in c and "gt(val,217)" in c


# Downscale and motion blur


def test_the_downscale_is_lanczos_with_2_lobes_in_linear_light():
    assert chains.downscale_chain(1920, 1080) == (
        "zscale=tin=iec61966-2-1:t=linear:min=gbr:m=gbr:rin=full:r=full,format=gbrpf32le,"
        "zscale=w=1920:h=1080:f=lanczos:param_a=2,"
        "zscale=tin=linear:t=iec61966-2-1,format=gbrp")


def test_prep_downscales_before_the_motion_blur_and_only_when_the_size_changes():
    p = chains.prep_chain(100, 50, 3840, 2160)
    assert p.index("zscale") < p.index("minterpolate")
    assert "zscale" not in chains.prep_chain(100, 50, 1920, 1080)


@pytest.mark.parametrize("args, chain", [
    ((100, 50, 180.0, 4), "minterpolate=fps=400:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,tmix=frames=4,fps=50"),
    ((100, 50, 90.0, 16), "minterpolate=fps=1600:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,tmix=frames=8,fps=50"),
    ((100, 50, 360.0, 1), "tmix=frames=2,fps=50"),
    ((100, 50, 180.0, 1), "fps=50"),
    ((100, 100, 180.0, 4, 0.4), "minterpolate=fps=400:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,"
                                "tmix=frames=2,fps=100"),
])
def test_the_shutter_averages_the_in_betweens_of_one_open_shutter(args, chain):
    assert chains.motion_blur_chain(*args) == chain


# Spill roll-off


def test_spill_rolloff_at_1080p_is_the_showcase_graph():
    s = chains.spill_rolloff()
    assert s.startswith("split=3[sp0][sp1][sp2];[sp1]scale=480:270:flags=area")
    assert "[sp2]scale=960:540:flags=area" in s and s.count("scale=1920:1080:flags=bicubic") == 2
    assert s.count("dilation") == 14 and "gblur=sigma=6[spr0]" in s and "gblur=sigma=3[spgr]" in s
    assert "-T)" not in s
    assert_wired(f"[0:v]{s}[out]")


def test_spill_rolloff_scales_with_the_frame_so_a_draft_graph_fits():
    s = chains.spill_rolloff(960, 540, tag="d")
    assert "scale=240:135:flags=area" in s and "scale=480:270:flags=area" in s
    assert s.count("scale=960:540:flags=bicubic") == 2 and "1920" not in s
    assert_wired(f"[0:v]{s}[out]")


def test_spill_rolloff_fades_out_the_mask_before_t_off():
    assert "*clip((1.0-T)/0.4,0,1)*255" in chains.spill_rolloff(t_off=1.0, fade=0.4)


def test_spill_rolloff_turns_clipped_white_into_a_red_wash():
    s = chains.spill_rolloff()
    knees = {int(c): (int(k), float(m)) for c, k, m in
             re.findall(r"c(\d)_expr='A-B/255\*max\(A-(\d+),0\)\*([\d.]+)'", s)}
    assert set(knees) == {0, 1, 2}

    def out(plane, a, mask=255):
        k, m = knees[plane]
        return a - mask / 255 * max(a - k, 0) * m

    g, b, r = out(0, 255), out(1, 255), out(2, 255)
    assert r > g > b and r - g > 60
    assert out(2, 255, mask=0) == 255 and out(2, 90) == 90


# LUT model


@pytest.mark.parametrize("name", list(luts.LUTS))
def test_the_grey_ramp_stays_monotone(name):
    assert luts.grey_ramp_slope(luts.LUTS[name]).min() >= -1e-6


def test_the_night_toe_keeps_shadow_detail():
    assert luts.grey_ramp_slope(luts.LUTS["lhr_night"]).min() * 255 > 0.5


def test_a_neutral_recipe_leaves_greys_and_soft_colours_alone():
    g = np.linspace(0, 0.9, 200)
    assert np.abs(luts.apply(np.stack([g] * 3, 1), NEUTRAL) - g[:, None]).max() < 1e-4
    soft = np.array([[0.5, 0.45, 0.4], [0.3, 0.32, 0.36], [0.62, 0.6, 0.6]])
    assert np.abs(luts.apply(soft, NEUTRAL) - soft).max() < 1e-4


def test_a_neutral_recipe_still_rolls_off_white_and_the_gamut_edge():
    white = luts.apply(np.ones((1, 3)), NEUTRAL)[0]
    assert 0.99 < white.min() < 1.0
    red = luts.apply(np.array([[1.0, 0.0, 0.0]]), NEUTRAL)[0]
    assert red[0] < 0.99 and red[1] > 0.0


@pytest.mark.parametrize("name", ["lhr_golden", "lhr_night"])
@pytest.mark.parametrize("hx, max_dhue, min_sat", [("FF9404", 0.6, 0.97), ("005F86", 1.4, 0.97),
                                                   ("5B2C8F", 0.1, 0.96)])
def test_brand_hues_keep_their_hue_and_saturation(name, hx, max_dhue, min_sat):
    for r in luts.swatch_shift(hx, luts.LUTS[name]):
        assert abs(r["dhue_deg"]) <= max_dhue
        assert r["sat_ratio"] >= min_sat


def test_full_intensity_orange_is_not_clipped():
    out = luts.apply(luts.hex_rgb("FF9404")[None], luts.LUTS["lhr_golden"])[0]
    assert 0.99 < out[0] < 1.0
    assert luts.swatch_shift("FF9404", luts.LUTS["lhr_golden"], exposures=(1.0,))[0]["sat_ratio"] > 0.97


def test_the_luts_do_not_protect_the_brand_dark_grey():
    # #343434 is a grey, so the split tone cools it and the toe darkens it. Graphics in it use the title preset.
    for name in ("lhr_golden", "lhr_night"):
        lab_in = oklab("343434")
        lab_out = oklab(luts.apply(luts.hex_rgb("343434")[None], luts.LUTS[name])[0])
        assert lab_out[2] < -0.009 and -0.03 < lab_out[0] - lab_in[0] < -0.02
        assert np.linalg.norm(lab_out - lab_in) < 0.035


def test_the_golden_split_tone_cools_the_shadows_and_warms_the_highs():
    p = luts.LUTS["lhr_golden"]
    shadow, high = (oklab(luts.apply(np.full((1, 3), v), p)[0]) for v in (0.2, 0.7))
    assert shadow[2] < -0.005 and high[2] > 0.005


def test_write_cube_has_the_header_and_red_changes_fastest(tmp_path):
    n = 5
    cube = luts.write_cube(tmp_path / "t.cube", "t", n, luts.LUTS["lhr_golden"])
    lines = (tmp_path / "t.cube").read_text(encoding="utf-8").splitlines()
    assert lines[0] == 'TITLE "t"'
    assert lines[2:5] == [f"LUT_3D_SIZE {n}", "DOMAIN_MIN 0.0 0.0 0.0", "DOMAIN_MAX 1.0 1.0 1.0"]
    rows = np.array([[float(v) for v in ln.split()] for ln in lines[5:]])
    assert rows.shape == (n ** 3, 3)
    assert np.all((rows >= 0) & (rows <= 1))
    step = np.linspace(0, 1, n)
    for k in (1, n, n * n, n ** 3 - 1):
        r, g, b = step[k % n], step[(k // n) % n], step[k // (n * n)]
        expect = luts.apply(np.array([[r, g, b]]), luts.LUTS["lhr_golden"])[0]
        assert rows[k] == pytest.approx(expect, abs=1e-6)
    assert cube.shape == (n, n, n, 3)
    assert b"\r" not in (tmp_path / "t.cube").read_bytes()


def test_ensure_builds_a_missing_or_stale_lut_only(tmp_path, monkeypatch):
    assert luts.ensure(tmp_path, ["lhr_night"], size=3) == [tmp_path / "lhr_night.cube"]
    assert luts.ensure(tmp_path, ["lhr_night"], size=3) == []
    assert luts.ensure(tmp_path, ["lhr_night"], size=4) == [tmp_path / "lhr_night.cube"]
    changed = dict(luts.LUTS["lhr_night"], sat=1.05)
    monkeypatch.setitem(luts.LUTS, "lhr_night", changed)
    assert luts.ensure(tmp_path, ["lhr_night"], size=4) == [tmp_path / "lhr_night.cube"]
    with pytest.raises(ValueError, match="unknown LUT"):
        luts.ensure(tmp_path, ["lhr_day"])


def test_an_interrupted_lut_write_leaves_no_lut_that_looks_current(tmp_path, monkeypatch):
    savetxt = np.savetxt

    def stop(f, x, **kw):
        savetxt(f, x[:3], **kw)
        raise OSError("disk full")

    monkeypatch.setattr(luts.np, "savetxt", stop)
    with pytest.raises(OSError, match="disk full"):
        luts.ensure(tmp_path, ["lhr_night"], size=3)
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setattr(luts.np, "savetxt", savetxt)
    assert luts.ensure(tmp_path, ["lhr_night"], size=3) == [tmp_path / "lhr_night.cube"]
    good = (tmp_path / "lhr_night.cube").read_bytes()
    monkeypatch.setattr(luts.np, "savetxt", stop)
    with pytest.raises(OSError):
        luts.ensure(tmp_path, ["lhr_night"], size=4)
    assert [p.name for p in tmp_path.iterdir()] == ["lhr_night.cube"]
    assert (tmp_path / "lhr_night.cube").read_bytes() == good


def test_the_report_prints_the_brand_check(tmp_path):
    p = luts.LUTS["lhr_golden"]
    out = io.StringIO()
    luts.report("lhr_golden", p, luts.write_cube(tmp_path / "g.cube", "g", 5, p), out)
    text = out.getvalue()
    assert "grey ramp monotone: True" in text and "orange FF9404" in text and "-0.5 0.98" in text


# CLI


def test_cli_luts_writes_every_lut_to_the_out_folder(tmp_path):
    out = io.StringIO()
    assert cli.main(["luts", "--out", str(tmp_path), "--size", "3"], stdout=out) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(f"{n}.cube" for n in luts.LUTS)
    assert "wrote 3 LUTs" in out.getvalue()


def test_cli_luts_builds_and_reports_a_size_2_lut(tmp_path):
    out = io.StringIO()
    assert cli.main(["luts", "lhr_golden", "--size", "2", "--out", str(tmp_path)], stdout=out) == 0
    assert "fewer than 3 points" in out.getvalue() and "wrote 1 LUTs" in out.getvalue()
    assert len((tmp_path / "lhr_golden.cube").read_text(encoding="utf-8").splitlines()) == 5 + 2 ** 3


def test_cli_luts_defaults_to_the_repo_out_folder():
    args = cli.parse_args(["luts"])
    assert args.out == luts.OUT and args.names == list(luts.LUTS)
    assert luts.OUT.parts[-4:] == ("out", "beamng", "media", "luts")


@pytest.mark.parametrize("argv, message", [
    (["luts", "lhr_day"], "unknown LUT lhr_day"),
    (["luts", "--size", "1"], "--size must be 2 or more"),
    (["apply", "course", "a.png", "b.png", "--size", "1080p"], "give WxH"),
    (["apply", "course", "a.mp4", "b.mp4", "--prep", "--src-size", "4k"], "--src-size '4k': give WxH"),
    (["apply", "golden", "a.png", "b.png"], "invalid choice"),
])
def test_cli_rejects_bad_input(argv, message, capsys):
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert message in capsys.readouterr().err


def test_cli_apply_writes_one_still_for_an_image(tmp_path):
    out = io.StringIO()
    assert cli.main(["apply", "course", "in.png", "out.jpg", "--lut-dir", str(tmp_path), "--dry-run"],
                    stdout=out) == 0
    cmd = out.getvalue()
    assert "-frames:v 1 -q:v 2 out.jpg" in cmd and "[0:v]scale=1920:1080:flags=lanczos,format=gbrp,lut3d" in cmd
    assert not any(tmp_path.iterdir())


def test_cli_apply_encodes_a_clip_with_grain_tuning_and_optional_motion_blur(tmp_path):
    args = cli.parse_args(["apply", "gopro", "in.mp4", "out.mp4", "--lut-dir", str(tmp_path), "--prep",
                           "--size", "1280x720", "--no-texture"])
    cmd = cli.apply_command(args)
    g = cmd[cmd.index("-filter_complex") + 1]
    assert g.startswith("[0:v]minterpolate=fps=400") and g.index("tmix") < g.index("scale=1280:720")
    assert g.endswith(":interp=tetrahedral[out]")
    assert cmd[-1] == "out.mp4" and ["-crf", "14"] == cmd[cmd.index("-crf"):cmd.index("-crf") + 2]
    assert "grain" in cmd


def test_cli_apply_prep_downscales_a_larger_source_before_the_motion_blur(tmp_path):
    args = cli.parse_args(["apply", "course", "in.mp4", "out.mp4", "--lut-dir", str(tmp_path), "--prep",
                           "--src-size", "3840x2160"])
    cmd = cli.apply_command(args)
    g = cmd[cmd.index("-filter_complex") + 1]
    assert g.startswith("[0:v]zscale=tin=iec61966-2-1:t=linear") and "zscale=w=1920:h=1080" in g
    assert g.index("zscale=w=1920:h=1080") < g.index("minterpolate=fps=400") < g.index("tmix")
