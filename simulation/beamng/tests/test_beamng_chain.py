import json

import numpy as np
import pytest
from test_beamng_mesh import make_glb

from beamng.mesh import chain, vehicle
from beamng.paths import BEAMNG

SPEC = {"rear": {"centre_xz": [0.0, 0.0], "radius_m": 0.1}, "front": {"centre_xz": [0.2, 0.02], "radius_m": 0.03},
        "half_height_m": 0.01, "texture_repeat_m": 0.1}


def centre_line(n=2000):
    parts, total = chain.belt(SPEC)
    pts, out = [], []
    for part in parts:
        if part[0] == "line":
            _, _, a, b, normal = part
            pts += [a + t * (b - a) for t in np.linspace(0, 1, n, endpoint=False)]
            out += [normal] * n
        else:
            _, _, c, r, start, sweep = part
            for a in np.linspace(start, start + sweep, n, endpoint=False):
                pts.append(c + r * np.array([np.cos(a), np.sin(a)]))
                out.append(np.array([np.cos(a), np.sin(a)]))
    return np.array(pts), np.array(out), total


def test_belt_has_the_length_of_an_open_belt_round_two_sprockets():
    r1, r2, span = 0.1, 0.03, np.hypot(0.2, 0.02)
    beta = np.arcsin((r1 - r2) / span)
    want = 2 * np.sqrt(span ** 2 - (r1 - r2) ** 2) + r1 * (np.pi + 2 * beta) + r2 * (np.pi - 2 * beta)
    assert chain.belt(SPEC)[1] == pytest.approx(want, rel=1e-9)


def test_distance_runs_once_round_the_chain_and_offset_is_the_outward_distance():
    pts, out, total = centre_line()
    s, d = chain.coords(pts, SPEC)
    assert np.abs(d).max() < 1e-9
    assert np.all(np.diff(s) > 0) and s[0] == pytest.approx(0.0, abs=1e-9) and s[-1] < total
    s2, d2 = chain.coords(pts + 0.005 * out, SPEC)
    assert d2 == pytest.approx(0.005, abs=1e-9)
    # the start point may come back as the full length, which is the same place round the chain
    assert np.minimum(np.abs(s2 - s), total - np.abs(s2 - s)).max() < 1e-6


def test_uvs_tile_the_texture_a_whole_number_of_times_round_the_chain():
    pts, out, total = centre_line()
    uv = chain.uvs(np.stack([pts[:, 0], np.zeros(len(pts)), pts[:, 1]], axis=1), SPEC)
    repeats = round(total / SPEC["texture_repeat_m"])
    assert uv[:, 0].min() == pytest.approx(0.0, abs=1e-9) and repeats - 0.01 < uv[:, 0].max() < repeats
    edge = np.stack([pts[:, 0], np.zeros(len(pts)), pts[:, 1]], axis=1) + 0.01 * np.insert(out, 1, 0.0, axis=1)
    assert chain.uvs(edge, SPEC)[:, 1] == pytest.approx(1.0, abs=1e-9), "v spans the link plate height"


def test_converter_gives_the_chain_mesh_its_chain_uvs(tmp_path):
    xz = np.array([[0.05, 0.1], [0.15, 0.06], [-0.1, 0.0]])
    positions = np.stack([xz[:, 0], np.full(3, -0.1), xz[:, 1]], axis=1)
    make_glb(tmp_path / "chain.glb", positions=positions, primitives=[([[0, 1, 2]], 0)], uvs=np.zeros((3, 2)))
    entry = {"mesh": "lhr_test_chain", "uvs": "chain"}
    mesh, _ = vehicle.convert_glb(tmp_path / "chain.glb", "lhr_test_chain", vehicle.FRAMES["z"],
                                  vehicle.MaterialRegistry("lhr_test"), uv_map=vehicle.uv_map({"chain": SPEC}, entry))
    want = chain.uvs(positions, SPEC) * [1.0, -1.0] + [0.0, 1.0]
    got = np.asarray(mesh.uvs, dtype=float)
    np.testing.assert_allclose(got, want, atol=1e-5)
    with pytest.raises(ValueError, match="unknown uvs"):
        vehicle.uv_map({"chain": SPEC}, {"mesh": "lhr_test_chain", "uvs": "planar"})
    assert vehicle.uv_map({}, {"mesh": "lhr_test_body"}) is None


def test_chain_spec_fits_the_cad_chain():
    s = json.loads((BEAMNG / "mesh" / "cockpit_meshes.json").read_text(encoding="utf-8"))
    entry = next(m for m in s["meshes"] if m["source"] == "chain.glb")
    assert entry["uvs"] == "chain"
    _, total = chain.belt(s["chain"])
    assert total == pytest.approx(52 * 0.015875, rel=0.01), "52 links of 5/8 in pitch"
