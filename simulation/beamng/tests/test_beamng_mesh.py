import json
import math
import struct
import xml.etree.ElementTree as ET
import zlib

import numpy as np
import pytest

from beamng.mesh import cones, gltf, vehicle
from beamng.mesh.__main__ import main

NS = {"c": "http://www.collada.org/2005/11/COLLADASchema"}
CUBE = np.array([[x, y, z] for x in (-1.0, 1.0) for y in (-1.0, 1.0) for z in (-1.0, 1.0)])
CUBE_TRIANGLES = [[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1],
                  [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]]
PAINT = {"name": "paint", "pbrMetallicRoughness": {"baseColorFactor": [0.5, 0.25, 0.125, 1.0],
                                                   "metallicFactor": 0.0, "roughnessFactor": 0.75}}
INDEX_DTYPES = {5121: "<u1", 5123: "<u2", 5125: "<u4"}


def tiny_png():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (gltf.PNG_MAGIC + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00\xff")) + chunk(b"IEND", b""))


def make_glb(path, positions=CUBE, primitives=None, *, index_type=5123, normals=None, uvs=None,
             node=None, materials=None, image=None, mode=None, used=None, required=None, sparse=False):
    blob, views, accessors = bytearray(), [], []

    def add(data):
        start = len(blob)
        blob.extend(data)
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": start, "byteLength": len(data)})
        return len(views) - 1

    def accessor(array, component, kind):
        accessors.append({"bufferView": add(array.tobytes()), "componentType": component,
                          "count": len(array), "type": kind})
        return len(accessors) - 1

    positions = np.asarray(positions, dtype="<f4")
    attributes = {"POSITION": accessor(positions, 5126, "VEC3")}
    accessors[0].update(min=positions.min(axis=0).tolist(), max=positions.max(axis=0).tolist())
    if normals is not None:
        attributes["NORMAL"] = accessor(np.asarray(normals, dtype="<f4"), 5126, "VEC3")
    if uvs is not None:
        attributes["TEXCOORD_0"] = accessor(np.asarray(uvs, dtype="<f4"), 5126, "VEC2")
    gltf_primitives = []
    for indices, material in primitives or [(CUBE_TRIANGLES, 0)]:
        array = np.asarray(indices, dtype=INDEX_DTYPES[index_type]).ravel()
        primitive = {"attributes": attributes, "indices": accessor(array, index_type, "SCALAR"),
                     "material": material}
        if mode is not None:
            primitive["mode"] = mode
        gltf_primitives.append(primitive)
    doc = {"asset": {"version": "2.0"}, "accessors": accessors, "bufferViews": views,
           "materials": json.loads(json.dumps(materials or [PAINT])),
           "meshes": [{"name": "part", "primitives": gltf_primitives}],
           "nodes": [dict(node or {}, mesh=0)], "scenes": [{"nodes": [0]}], "scene": 0}
    if image is not None:
        doc["images"] = [{"bufferView": add(image), "mimeType": "image/png"}]
        doc["textures"] = [{"source": 0}]
        doc["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
    if used:
        doc["extensionsUsed"] = used
    if required:
        doc["extensionsRequired"] = required
    if sparse:
        accessors[0]["sparse"] = {"count": 1, "indices": {"bufferView": 0, "componentType": 5125},
                                  "values": {"bufferView": 0}}
    doc["buffers"] = [{"byteLength": len(blob)}]
    text = json.dumps(doc).encode("utf-8")
    text += b" " * (-len(text) % 4)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(blob))
                     + struct.pack("<II", len(text), gltf.CHUNK_JSON) + text
                     + struct.pack("<II", len(blob), gltf.CHUNK_BIN) + bytes(blob))
    return path


def build(tmp_path, parts, out="out", **options):
    meshes = []
    for stem, glb in parts.items():
        make_glb(tmp_path / "parts" / f"{stem}.glb", **glb)
        meshes.append({"source": f"{stem}.glb", "mesh": f"lhr_test_{stem}", "groups": ["lhr_test_body"]})
    spec = tmp_path / "meshes.json"
    spec.write_text(json.dumps({"vehicle": "lhr_test", "source_dir": "unused", "meshes": meshes}))
    return vehicle.build_vehicle(spec, tmp_path / out, parts_dir=tmp_path / "parts", **options)


def read_dae(path):
    root = ET.parse(path).getroot()
    meshes = {}
    for geometry in root.iterfind(".//c:geometry", NS):
        sources = {}
        for source in geometry.iterfind("c:mesh/c:source", NS):
            kind = source.get("id").split("-mesh-")[-1]
            width = int(source.find(".//c:accessor", NS).get("stride"))
            sources[kind] = np.array(source.find("c:float_array", NS).text.split(), dtype=float).reshape(-1, width)
        groups = {t.get("material"): np.array(t.find("c:p", NS).text.split(), dtype=int).reshape(-1, 3, 3)
                  for t in geometry.iterfind("c:mesh/c:triangles", NS)}
        meshes[geometry.get("name")] = (sources, groups)
    nodes = [node.get("name") for node in root.iterfind(".//c:visual_scene/c:node", NS)]
    materials = [m.get("name") for m in root.iterfind(".//c:library_materials/c:material", NS)]
    return root, meshes, nodes, materials


def assert_references_resolve(root):
    ids = {element.get("id") for element in root.iter() if element.get("id")}
    sids = {element.get("sid") for element in root.iter() if element.get("sid")}
    for element in root.iter():
        for attribute in ("url", "source", "target"):
            value = element.get(attribute)
            if value and value.startswith("#"):
                assert value[1:] in ids
        if element.tag.endswith("}texture"):
            assert element.get("texture") in sids
    for source in root.iterfind(".//c:sampler2D/c:source", NS):
        assert source.text in sids
    for image in root.iterfind(".//c:surface/c:init_from", NS):
        assert image.text in ids


def corner_normals(sources, groups):
    corners = np.vstack(list(groups.values()))
    return sources["positions"][corners[:, :, 0]], sources["normals"][corners[:, :, 1]]


def test_dae_names_counts_and_frame(tmp_path):
    points = CUBE * 0.5 + [1.0, 2.0, 3.0]
    result = build(tmp_path, {"box": {"positions": points}})
    root, meshes, nodes, _ = read_dae(result.directory / "lhr_test.dae")
    assert_references_resolve(root)
    assert root.find("c:asset/c:up_axis", NS).text == "Z_UP"
    assert root.find("c:asset/c:unit", NS).get("meter") == "1"
    assert nodes == ["lhr_test_box"]
    sources, groups = meshes["lhr_test_box"]
    assert len(sources["positions"]) == 8
    assert sum(len(g) for g in groups.values()) == 12
    expected = np.column_stack([points[:, 1], -points[:, 0], points[:, 2]])
    np.testing.assert_allclose(sources["positions"], expected, atol=1e-6)
    assert (result.meshes, result.triangles) == (1, 12)


@pytest.mark.parametrize("node", [
    {"translation": [10.0, 0.0, 0.0], "rotation": [0.0, 0.0, math.sin(math.pi / 4), math.cos(math.pi / 4)],
     "scale": [2.0, 2.0, 2.0]},
    {"matrix": [0.0, 2.0, 0.0, 0.0, -2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 2.0, 0.0, 10.0, 0.0, 0.0, 1.0]},
])
def test_node_transform_applied(tmp_path, node):
    points = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
    result = build(tmp_path, {"tri": {"positions": points, "primitives": [([0, 1, 2], 0)], "node": node}})
    sources, _ = read_dae(result.directory / "lhr_test.dae")[1]["lhr_test_tri"]
    # (1, 0, 0) scales to (2, 0, 0), turns to (0, 2, 0), moves to (10, 2, 0): BeamNG (2, -10, 0).
    np.testing.assert_allclose(sources["positions"][0], [2.0, -10.0, 0.0], atol=1e-6)


def test_input_up_y(tmp_path):
    points = np.array([[1.0, 2.0, 3.0], [0.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    result = build(tmp_path, {"tri": {"positions": points, "primitives": [([0, 1, 2], 0)]}}, input_up="y")
    sources, _ = read_dae(result.directory / "lhr_test.dae")[1]["lhr_test_tri"]
    np.testing.assert_allclose(sources["positions"][0], [-3.0, -1.0, 2.0], atol=1e-6)


@pytest.mark.parametrize("scale", [[1.0, 1.0, 1.0], [-1.0, 1.0, 1.0], [1.0, -1.0, -1.0]])
@pytest.mark.parametrize(("crease", "count"), [(30.0, 6), (180.0, 8)])
def test_computed_normals_point_outward(tmp_path, scale, crease, count):
    result = build(tmp_path, {"box": {"node": {"scale": scale}}}, crease_deg=crease)
    sources, groups = read_dae(result.directory / "lhr_test.dae")[1]["lhr_test_box"]
    positions, normals = corner_normals(sources, groups)
    assert len(sources["normals"]) == count
    assert (np.einsum("ijk,ijk->ij", positions, normals) > 0).all()
    np.testing.assert_allclose(np.linalg.norm(sources["normals"], axis=1), 1.0, atol=1e-5)


def test_given_normals_are_kept_and_rotated(tmp_path):
    quad = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0]])
    given = np.tile([1.0, 0.0, 0.0], (4, 1))
    result = build(tmp_path, {"quad": {"positions": quad, "primitives": [([0, 1, 2, 0, 2, 3], 0)],
                                       "normals": given}})
    sources, _ = read_dae(result.directory / "lhr_test.dae")[1]["lhr_test_quad"]
    np.testing.assert_allclose(sources["normals"], [[0.0, -1.0, 0.0]])


def test_index_component_types_give_the_same_dae(tmp_path):
    outputs = [(build(tmp_path, {"box": {"index_type": kind}}, out=f"out{kind}").directory
                / "lhr_test.dae").read_bytes() for kind in INDEX_DTYPES]
    assert outputs[0] == outputs[1] == outputs[2]


def test_materials_json_matches_dae(tmp_path):
    materials = [{"name": name, "doubleSided": True,
                  "pbrMetallicRoughness": {"baseColorFactor": [value, value, value, 1.0], "metallicFactor": 0.0}}
                 for name, value in (("tyre", 0.1), ("rim", 0.6), ("stripe", 0.9))]
    primitives = [(CUBE_TRIANGLES[:4], 0), (CUBE_TRIANGLES[4:10], 1), (CUBE_TRIANGLES[10:], 2)]
    result = build(tmp_path, {"wheel": {"primitives": primitives, "materials": materials}})
    _, meshes, _, dae_materials = read_dae(result.directory / "lhr_test.dae")
    data = json.loads((result.directory / "main.materials.json").read_text())
    assert sorted(dae_materials) == sorted(data) == ["lhr_test_mat_rim", "lhr_test_mat_stripe", "lhr_test_mat_tyre"]
    assert {len(g) for g in meshes["lhr_test_wheel"][1].values()} == {4, 6, 2}
    for name, value in (("tyre", 0.1), ("rim", 0.6), ("stripe", 0.9)):
        entry = data[f"lhr_test_mat_{name}"]
        assert (entry["mapTo"], entry["class"], entry["version"]) == (f"lhr_test_mat_{name}", "Material", 1.5)
        assert entry["Stages"][0]["baseColorFactor"] == [value, value, value, 1.0]
        assert entry["Stages"][0]["roughnessFactor"] == 1.0
        assert entry["doubleSided"] is True


def test_blend_material_is_sorted_glass(tmp_path):
    visor = {"name": "visor", "alphaMode": "BLEND",
             "pbrMetallicRoughness": {"baseColorFactor": [0.02, 0.02, 0.03, 0.3], "metallicFactor": 0.0,
                                      "roughnessFactor": 0.04}}
    primitives = [(CUBE_TRIANGLES[:6], 0), (CUBE_TRIANGLES[6:], 1)]
    result = build(tmp_path, {"helmet": {"primitives": primitives, "materials": [PAINT, visor]}})
    data = json.loads((result.directory / "main.materials.json").read_text())
    glass, paint = data["lhr_test_mat_visor"], data["lhr_test_mat_paint"]
    assert (glass["translucent"], glass["translucentBlendOp"], glass["castShadows"],
            glass["translucentRecvShadows"]) == (True, "PreMulAlpha", False, True)
    assert glass["Stages"][0]["opacityFactor"] == pytest.approx(0.3)
    assert "doubleSided" not in glass
    assert not {"translucent", "translucentBlendOp", "castShadows", "opacityFactor"} & (set(paint) | set(paint["Stages"][0]))


def test_materials_shared_or_split_across_files(tmp_path):
    other = json.loads(json.dumps(PAINT))
    other["pbrMetallicRoughness"]["baseColorFactor"] = [0.0, 0.0, 1.0, 1.0]
    result = build(tmp_path, {"a": {}, "b": {}, "c": {"materials": [other]}})
    data = json.loads((result.directory / "main.materials.json").read_text())
    assert sorted(data) == ["lhr_test_mat_paint", "lhr_test_mat_paint_c"]
    assert data["lhr_test_mat_paint_c"]["Stages"][0]["baseColorFactor"] == [0.0, 0.0, 1.0, 1.0]


def test_texture_written_next_to_dae(tmp_path):
    uvs = np.tile([0.25, 0.25], (8, 1))
    result = build(tmp_path, {"box": {"image": tiny_png(), "uvs": uvs}})
    texture = result.directory / "lhr_test_mat_paint.color.png"
    assert texture.read_bytes() == tiny_png()
    data = json.loads((result.directory / "main.materials.json").read_text())
    assert data["lhr_test_mat_paint"]["Stages"][0]["baseColorMap"] == "/vehicles/lhr_test/lhr_test_mat_paint.color.png"
    root, meshes, _, _ = read_dae(result.directory / "lhr_test.dae")
    assert_references_resolve(root)
    assert root.find(".//c:library_images/c:image/c:init_from", NS).text == texture.name
    np.testing.assert_allclose(meshes["lhr_test_box"][0]["map-0"], np.tile([0.25, 0.75], (8, 1)))


def test_parts_without_uvs_get_projected_uvs(tmp_path):
    result = build(tmp_path, {"box": {}})
    sources, groups = read_dae(result.directory / "lhr_test.dae")[1]["lhr_test_box"]
    corners = np.vstack(list(groups.values()))
    uv = sources["map-0"][corners[:, :, 2]]
    e1, e2 = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
    assert (np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]) > 1e-3).all()


def test_two_runs_are_byte_identical(tmp_path):
    parts = {"box": {"image": tiny_png(), "uvs": np.tile([0.5, 0.5], (8, 1))}, "plain": {}}
    first = build(tmp_path, parts, out="one")
    second = build(tmp_path, parts, out="two")
    assert [p.name for p in first.files] == [p.name for p in second.files]
    for a, b in zip(first.files, second.files, strict=True):
        assert a.read_bytes() == b.read_bytes()


@pytest.mark.parametrize(("options", "message"), [
    ({"used": ["KHR_draco_mesh_compression"]}, "KHR_draco_mesh_compression"),
    ({"used": ["EXT_meshopt_compression"]}, "EXT_meshopt_compression"),
    ({"required": ["KHR_texture_transform"]}, "KHR_texture_transform"),
    ({"sparse": True}, "sparse"),
    ({"mode": 5}, "TRIANGLE_STRIP"),
    ({"image": b"\xff\xd8\xff\xe0jpeg", "uvs": np.zeros((8, 2))}, "Only PNG"),
])
def test_unsupported_input_fails_clearly(tmp_path, options, message):
    path = make_glb(tmp_path / "bad.glb", **options)
    with pytest.raises(gltf.GltfError, match=message):
        gltf.read_glb(path)


def test_non_glb_fails_clearly(tmp_path):
    path = tmp_path / "bad.glb"
    path.write_bytes(b"not a model at all")
    with pytest.raises(gltf.GltfError, match="not a binary glTF"):
        gltf.read_glb(path)


def test_cli_prints_summary_and_reports_errors(tmp_path, capsys):
    build(tmp_path, {"box": {}})
    args = ["vehicle", "--out", str(tmp_path / "cli"), "--spec", str(tmp_path / "meshes.json"),
            "--parts", str(tmp_path / "parts")]
    assert main(args) == 0
    assert "lhr_test: 1 meshes, 12 triangles, 1 materials" in capsys.readouterr().out
    make_glb(tmp_path / "parts" / "box.glb", used=["KHR_draco_mesh_compression"])
    assert main(args) == 1
    assert "error: box.glb uses KHR_draco_mesh_compression" in capsys.readouterr().err


def test_missing_source_and_bad_name_fail(tmp_path):
    spec = tmp_path / "meshes.json"
    spec.write_text(json.dumps({"vehicle": "lhr_test", "source_dir": "x",
                                "meshes": [{"source": "gone.glb", "mesh": "lhr_test_gone", "groups": []}]}))
    with pytest.raises(FileNotFoundError, match="lhr_test_gone"):
        vehicle.build_vehicle(spec, tmp_path / "out", parts_dir=tmp_path)
    make_glb(tmp_path / "box.glb")
    spec.write_text(json.dumps({"vehicle": "lhr_test", "source_dir": "x",
                                "meshes": [{"source": "box.glb", "mesh": "bad name", "groups": []}]}))
    with pytest.raises(ValueError, match="bad name"):
        vehicle.build_vehicle(spec, tmp_path / "out", parts_dir=tmp_path)


def jbeam_nodes(part):
    nodes, weight = {}, None
    for row in part["nodes"][1:]:
        if isinstance(row, dict):
            weight = row.get("nodeWeight", weight)
        else:
            nodes[row[0]] = (np.array(row[1:4], dtype=float), weight)
    return nodes


def test_cone_vehicle(tmp_path):
    geometry = cones.load_cone_geometry()
    result = cones.build_cones(tmp_path)
    folder = result.directory
    jbeam = json.loads((folder / "lhr_fsae_cone.jbeam").read_text())
    _, meshes, nodes, dae_materials = read_dae(folder / "lhr_fsae_cone.dae")
    materials = json.loads((folder / "main.materials.json").read_text())
    assert sorted(dae_materials) == sorted(materials)
    assert json.loads((folder / "info.json").read_text())["default_pc"] in geometry.CONE_SPECS
    for config, spec in geometry.CONE_SPECS.items():
        setup = json.loads((folder / f"{config}.pc").read_text())
        assert setup["mainPartName"] == "lhr_fsae_cone"
        part = jbeam[setup["parts"][cones.SLOT]]
        part_nodes = jbeam_nodes(part)
        assert sum(weight for _, weight in part_nodes.values()) == pytest.approx(spec.mass_kg * cones.MASS_SCALE)
        assert part_nodes["tip"][0][2] == pytest.approx(spec.height_m)
        mesh = part["flexbodies"][1][0]
        assert mesh in nodes
        assert len(meshes[mesh][1]) == 2
        top = meshes[mesh][0]["positions"][:, 2].max()
        assert top == pytest.approx(spec.height_m)
        centre = np.mean([position for position, _ in part_nodes.values()], axis=0)
        for triangle in part["triangles"][1:]:
            a, b, c = (part_nodes[name][0] for name in triangle)
            assert np.dot(np.cross(b - a, c - a), (a + b + c) / 3 - centre) > 0
        assert (folder / f"info_{config}.json").is_file()
        # The vehicle selector shows this weight, so it must be the mass of the nodes, MASS_SCALE included.
        info = json.loads((folder / f"info_{config}.json").read_text())
        assert info["Weight"] == pytest.approx(sum(weight for _, weight in part_nodes.values()))
        # A light, soft cone made the game unstable under the car. Each node has 4 beams.
        beam = next(row for row in part["beams"][1:] if isinstance(row, dict))
        light = min(weight for _, weight in part_nodes.values())
        assert light >= 0.25
        assert beam["beamSpring"] >= 19000.0
        assert 4 * beam["beamDamp"] * cones.PHYSICS_DT / light < 0.4
        assert math.sqrt(4 * beam["beamSpring"] / light) < 3540.0


def test_static_cones_have_one_shape_for_each_kind_with_their_own_materials(tmp_path):
    geometry = cones.load_cone_geometry()
    result = cones.build_cones(tmp_path)
    folder = tmp_path / cones.STATIC_DIR
    materials = json.loads((folder / "main.materials.json").read_text())
    vehicle_materials = json.loads((result.directory / "main.materials.json").read_text())
    assert not set(materials) & set(vehicle_materials)          # no clash when both are loaded
    used = set()
    for config, spec in geometry.CONE_SPECS.items():
        path = folder / f"{cones.STATIC_PREFIX}_{config}.dae"
        assert path in result.files and cones.static_shape(config) == f"/{cones.STATIC_DIR}/{path.name}"
        root, meshes, nodes, dae_materials = read_dae(path)
        assert_references_resolve(root)
        assert nodes == [f"{cones.STATIC_PREFIX}_{config}"] and len(dae_materials) == 2
        positions = meshes[nodes[0]][0]["positions"]
        # The base centre is the origin, so the course tool puts the shape where the cone stands.
        assert positions[:, 2].min() == pytest.approx(0.0) and positions[:, 2].max() == pytest.approx(spec.height_m)
        assert np.abs(positions[:, :2]).max() == pytest.approx(spec.base_width_m / 2)
        used.update(dae_materials)
    assert used == set(materials)


def test_real_parts_convert(tmp_path):
    spec = json.loads(vehicle.DEFAULT_SPEC.read_text())
    result = vehicle.build_vehicle(vehicle.DEFAULT_SPEC, tmp_path)
    root = ET.parse(result.directory / f"{spec['vehicle']}.dae").getroot()
    nodes = [node.get("name") for node in root.iterfind(".//c:visual_scene/c:node", NS)]
    parts = vehicle.REPO / spec["source_dir"]
    present = [e for e in spec["meshes"] if not e.get("optional") or (parts / e["source"]).is_file()]
    assert nodes == [entry["mesh"] for entry in present]
    dae_materials = [m.get("name") for m in root.iterfind(".//c:library_materials/c:material", NS)]
    assert sorted(dae_materials) == sorted(json.loads((result.directory / "main.materials.json").read_text()))
    wheels = {g.get("name")[-2:]: g for g in root.iterfind(".//c:geometry", NS) if "_wheel_" in g.get("name")}
    assert len(wheels["fl"].findall("c:mesh/c:triangles", NS)) == 3
    centre = {name: np.array(wheels[name].find("c:mesh/c:source/c:float_array", NS).text.split(), dtype=float)
              .reshape(-1, 3).mean(axis=0) for name in ("fl", "fr", "rl")}
    assert centre["fl"][0] > 0 > centre["fr"][0]
    assert centre["rl"][1] > centre["fl"][1] + 1.0


def wheel_glb(path, tilt_deg, segments=24, spokes=6):
    # A tire tube plus spokes: rotationally symmetric about y, tilted about x by tilt_deg.
    angles = np.linspace(0.0, 2 * math.pi, segments, endpoint=False)
    ring = [[0.2 * math.cos(a), y, 0.2 * math.sin(a)] for y in (-0.09, 0.09) for a in angles]
    triangles = []
    for i in range(segments):
        j = (i + 1) % segments
        triangles += [[i, j, segments + j], [i, segments + j, segments + i]]
    centre = len(ring)
    ring.append([0.0, 0.0, 0.0])
    for k in range(spokes):
        i = k * segments // spokes
        triangles.append([centre, i, segments + i])
    t = math.radians(tilt_deg)
    rot = np.array([[1, 0, 0], [0, math.cos(t), -math.sin(t)], [0, math.sin(t), math.cos(t)]])
    positions = np.array(ring) @ rot.T + [0.0, 0.6, 0.2]
    make_glb(path, positions, [(triangles, 0)])
    return positions, np.array(triangles)


def spin_tilt(positions, triangles):
    return vehicle.spin_alignment(np.asarray(positions, dtype=float), triangles)[2]


def test_spin_alignment_finds_the_tilt_of_a_wheel(tmp_path):
    positions, triangles = wheel_glb(tmp_path / "w.glb", 1.5)
    assert spin_tilt(positions @ vehicle.FRAMES["z"].T, triangles) == pytest.approx(1.5, abs=1e-6)


@pytest.mark.parametrize("spin,expected", [(True, 0.0), (False, 1.5)])
def test_spin_flag_turns_a_tilted_wheel_onto_its_axle(tmp_path, spin, expected):
    _, triangles = wheel_glb(tmp_path / "w.glb", 1.5)
    registry = vehicle.MaterialRegistry("lhr_test")
    mesh, notes = vehicle.convert_glb(tmp_path / "w.glb", "lhr_test_wheel", vehicle.FRAMES["z"], registry,
                                      align_spin=spin)
    assert spin_tilt(mesh.positions, triangles) == pytest.approx(expected, abs=1e-6)
    assert any("1.50 deg" in n for n in notes) == spin
    if spin:
        before = np.asarray(wheel_glb(tmp_path / "w2.glb", 0.0)[0]) @ vehicle.FRAMES["z"].T
        assert np.allclose(mesh.positions.mean(0), before.mean(0), atol=1e-3)


def test_spin_alignment_rejects_a_part_with_no_clear_axis():
    octahedron = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], dtype=float)
    faces = np.array([[a, b, c] for a in (0, 1) for b in (2, 3) for c in (4, 5)])
    with pytest.raises(ValueError, match="no clear spin axis"):
        vehicle.spin_alignment(octahedron, faces)


def test_spec_marks_every_wheel_for_spin_alignment():
    spec = json.loads(vehicle.DEFAULT_SPEC.read_text(encoding="utf-8"))
    wheels = [m for m in spec["meshes"] if m["source"].startswith("wheel_")]
    assert len(wheels) == 4
    assert all(m.get("spin") is True for m in wheels)
    assert not any(m.get("spin") for m in spec["meshes"] if m not in wheels)


def test_a_missing_optional_part_is_skipped_with_a_warning(tmp_path):
    # The side wings need a Blender build that splits them out of the body. Until then the template build skips them.
    spec = json.loads(vehicle.DEFAULT_SPEC.read_text())
    wings = [e for e in spec["meshes"] if e["mesh"] == "lhr_orion_side_wings"]
    assert wings and wings[0].get("optional") is True
    spec["meshes"] = [e for e in spec["meshes"] if e["mesh"] in ("lhr_orion_body", "lhr_orion_side_wings")]
    spec["source_dir"] = str(vehicle.REPO / spec["source_dir"])
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    result = vehicle.build_vehicle(path, tmp_path / "out")
    assert result.meshes == 1
    assert any("lhr_orion_side_wings: optional" in w for w in result.warnings)
    spec["meshes"][-1] = dict(wings[0], optional=False)
    path.write_text(json.dumps(spec), encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        vehicle.build_vehicle(path, tmp_path / "out2")
