"""
Checks on the committed part meshes in meshes/parts/.

The raw CAD export is not in git, so CI cannot rebuild the parts the way
lhr_gazebo regenerates its SDFs. What it can check is that the committed
files are the ones ``build_parts.py`` wrote: the manifest records each
file's hash and the hash of the script itself, so a hand-edited GLB, a
missing file, or a script edited without a rebuild all fail here. Whoever
has the export runs ``build_parts.py --check`` for the byte-for-byte rebuild.

The geometry checks re-derive the frame from the vertices, as test_mesh.py
does for orion.stl, because the failures that matter are quiet: a part in
millimetres, in its own local frame, or Y-up draws in the wrong place and
raises nothing.
"""

from array import array
import hashlib
import json
import math
from pathlib import Path
import struct

from lhr_vehicle import load_vehicle
from lhr_vehicle.articulation import CORNERS, load_parts
import pytest

MESHES = Path(__file__).resolve().parents[1] / 'meshes'
PARTS = MESHES / 'parts'
MANIFEST = PARTS / 'parts.json'
TOL_M = 0.001
# The scene goes out as one latched message and into every recording that
# shows the car. orion.stl, which a viewer fetches once, is 4.2 MB.
BUDGET_BYTES = 4_000_000


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_glb(path):
    """Return (positions, [(material name, rgba, triangles)]) from one of our GLBs."""
    raw = Path(path).read_bytes()
    magic, version, length = struct.unpack('<III', raw[:12])
    assert (magic, version, length) == (0x46546C67, 2, len(raw)), path
    json_len, json_type = struct.unpack('<II', raw[12:20])
    assert json_type == 0x4E4F534A
    doc = json.loads(raw[20:20 + json_len])
    bin_len, bin_type = struct.unpack('<II', raw[20 + json_len:28 + json_len])
    assert bin_type == 0x004E4942 and doc['buffers'][0]['byteLength'] == bin_len
    blob = raw[28 + json_len:28 + json_len + bin_len]

    def values(index, typecode):
        acc = doc['accessors'][index]
        view = doc['bufferViews'][acc['bufferView']]
        width = 3 if acc['type'] == 'VEC3' else 1
        out = array(typecode)
        out.frombytes(blob[view['byteOffset']:view['byteOffset'] + view['byteLength']])
        assert len(out) == acc['count'] * width
        return acc, out

    acc, flat = values(0, 'f')
    positions = [tuple(flat[i:i + 3]) for i in range(0, len(flat), 3)]
    for axis in range(3):
        assert acc['min'][axis] == min(p[axis] for p in positions)
        assert acc['max'][axis] == max(p[axis] for p in positions)
    prims = []
    for prim in doc['meshes'][0]['primitives']:
        assert prim['attributes'] == {'POSITION': 0} and prim['mode'] == 4
        idx_acc = doc['accessors'][prim['indices']]
        _, idx = values(prim['indices'], 'H' if idx_acc['componentType'] == 5123 else 'I')
        assert max(idx) < len(positions)
        material = doc['materials'][prim['material']]
        prims.append((material['name'], material['pbrMetallicRoughness']['baseColorFactor'],
                      [tuple(idx[i:i + 3]) for i in range(0, len(idx), 3)]))
    return positions, prims


@pytest.fixture(scope='module')
def manifest():
    return json.loads(MANIFEST.read_text())


@pytest.fixture(scope='module')
def meshes(manifest):
    return {p['name']: read_glb(PARTS / p['file']) for p in manifest['parts']}


def test_every_committed_file_is_the_one_the_manifest_records(manifest):
    listed = {p['file']: p['sha256'] for p in manifest['parts']}
    assert {p.name for p in PARTS.iterdir()} == set(listed) | {MANIFEST.name}
    for name, digest in listed.items():
        assert _sha(PARTS / name) == digest, f'{name} changed without build_parts.py'


def test_assets_were_built_by_the_committed_script(manifest):
    """Edit build_parts.py and you must rerun it: the parts record its hash."""
    assert manifest['build_script_sha256'] == _sha(MESHES / 'build_parts.py'), (
        'build_parts.py changed since meshes/parts/ was built; rerun it on the CAD export '
        '(meshes/README.md)')


def test_manifest_names_its_inputs_and_parts(manifest):
    expected = {'sprung_body.stl', 'suspension_hardpoints_m.csv'} | {
        f'{kind}_{c.upper()}.stl' for kind in ('wheel', 'upright') for c in CORNERS}
    assert set(manifest['inputs']) == expected
    assert all(len(d) == 64 for d in manifest['inputs'].values())
    assert sorted(p['name'] for p in manifest['parts']) == sorted(
        ['body', *(f'{k}_{c}' for k in ('upright', 'wheel') for c in CORNERS)])


def test_parts_stay_inside_the_size_budget(manifest):
    total = sum((PARTS / p['file']).stat().st_size for p in manifest['parts'])
    assert total <= BUDGET_BYTES, f'{total} bytes of part meshes'


def test_vertex_and_triangle_counts_match_the_manifest(manifest, meshes):
    for part in manifest['parts']:
        positions, prims = meshes[part['name']]
        assert len(positions) == part['vertices']
        assert sum(len(tris) for _, _, tris in prims) == part['triangles']


def test_body_is_in_metres_z_up_and_on_the_ground(meshes):
    positions, _ = meshes['body']
    lo = [min(p[i] for p in positions) for i in range(3)]
    hi = [max(p[i] for p in positions) for i in range(3)]
    length, width, height = (hi[i] - lo[i] for i in range(3))
    assert 2.0 < length < 4.0 and 1.0 < width < 2.0 and 0.5 < height < 2.0
    assert abs(lo[2]) < 0.05, 'the body does not sit on z = 0'
    assert lo[0] < -1.5494 < 0.0 < hi[0] < 1.5, 'CAD origin is not the front axle'


def test_wheel_centres_agree_with_vehicle_yaml(manifest):
    veh = load_vehicle()
    centres = {c: manifest['corners'][c]['wheel_center_m'] for c in CORNERS}
    assert abs(centres['fl'][0]) < TOL_M and abs(centres['fr'][0]) < TOL_M
    for front, rear in (('fl', 'rl'), ('fr', 'rr')):
        assert abs(centres[front][0] - centres[rear][0] - veh.wheelbase_m) < TOL_M
    for left, right in (('fl', 'fr'), ('rl', 'rr')):
        assert abs(centres[left][1] - centres[right][1] - veh.track_m) < TOL_M
    assert manifest['rear_axle_x_m'] == centres['rl'][0]


@pytest.mark.parametrize('corner', CORNERS)
def test_each_wheel_mesh_is_centred_on_its_wheel_centre(manifest, meshes, corner):
    """A part exported in its own local frame would sit at the CAD origin."""
    positions, _ = meshes[f'wheel_{corner}']
    centre = manifest['corners'][corner]['wheel_center_m']
    for axis in (0, 2):
        mid = (min(p[axis] for p in positions) + max(p[axis] for p in positions)) / 2
        assert abs(mid - centre[axis]) < TOL_M
    lo = min(p[1] for p in positions)
    hi = max(p[1] for p in positions)
    assert lo < centre[1] < hi


@pytest.mark.parametrize('corner', CORNERS)
def test_each_upright_holds_its_ball_joints(manifest, meshes, corner):
    """The steer axis runs through the upright; 15 mm covers the joint housings."""
    positions, _ = meshes[f'upright_{corner}']
    lo = [min(p[i] for p in positions) - 0.015 for i in range(3)]
    hi = [max(p[i] for p in positions) + 0.015 for i in range(3)]
    for point in manifest['corners'][corner]['steer_axis_m'].values():
        assert all(lo[i] <= point[i] <= hi[i] for i in range(3)), point


@pytest.mark.parametrize('corner', CORNERS)
def test_each_wheel_carries_one_stripe_on_the_tyre(manifest, meshes, corner):
    """One mark, so 84 degrees per frame cannot alias the way five spokes do."""
    positions, prims = meshes[f'wheel_{corner}']
    by_name = {name: tris for name, _, tris in prims}
    assert set(by_name) == {'tyre', 'rim', 'stripe'}
    assert len(by_name['stripe']) > 50
    c = manifest['corners'][corner]
    centre, axle = c['wheel_center_m'], c['axle']
    limits = manifest['wheel_materials']
    up = [0.0, 0.0, 1.0]
    dot = sum(u * a for u, a in zip(up, axle))
    up = [u - dot * a for u, a in zip(up, axle)]
    for tri in by_name['stripe']:
        mid = [sum(positions[i][k] for i in tri) / 3 - centre[k] for k in range(3)]
        along = sum(m * a for m, a in zip(mid, axle))
        radial = [m - along * a for m, a in zip(mid, axle)]
        radius = math.sqrt(sum(r * r for r in radial))
        assert radius > limits['tyre_inner_radius_m']
        cos = sum(r * u for r, u in zip(radial, up)) / (radius * math.sqrt(sum(u * u for u in up)))
        assert math.degrees(math.acos(min(1.0, cos))) <= limits['stripe_half_angle_deg'] + 1e-6


def test_loader_reads_every_part_and_corner():
    parts = load_parts(MANIFEST)
    assert {p.frame for p in parts.parts} == {
        'orion_body', *(f'orion_{k}_{c}' for k in ('upright', 'wheel') for c in CORNERS)}
    for part in parts.parts:
        assert part.file.is_file() and _sha(part.file) == part.sha256
