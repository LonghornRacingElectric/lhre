#!/usr/bin/env python3
r"""
Build the moving-part meshes in ``parts/`` from the 12/7 Orion CAD exports.

Not part of the ROS package and not installed. It lives here for the same
reason as ``build_mesh.py``: an asset nobody can rebuild is an asset nobody
can correct, and ``parts/parts.json`` records the hash of this script, so
``test/test_parts.py`` fails when the script changes and the committed
assets do not.

The two exports are not in git. Both are on SharePoint under _VMS_ >
Autonomous > CAD Exports. The first has the body, uprights and wheels,
``2026-12-07-orion-viewer-meshes-r13248.zip`` (sha256
``7aef23b0b55b62a30981de69ad041dcdf73d27306fd948cf311b43267c1a0c6d``):

https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/CAD%20Exports/2026-12-07-orion-viewer-meshes-r13248.zip

The add-on has the suspension links, dampers and seated driver,
``2026-12-07-orion-suspension-driver-addon.zip`` (sha256
``b33817a1fa50efb5ff3a8e034b6f3faac74f1ad527cd8b98245444c824b96436``):

https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/CAD%20Exports/2026-12-07-orion-suspension-driver-addon.zip

Unzip each into a directory of its own; their files sit at the top level.
Needs numpy, which the ROS packages do not depend on:

    uv run --with numpy python build_parts.py <unzipped export> <unzipped add-on>
    uv run --with numpy python build_parts.py <unzipped export> <unzipped add-on> --check

``--check`` rebuilds in memory and compares bytes with the committed files.

The first export holds nine binary STLs in one shared CAD frame (x forward, y left,
z up, front axle at x = 0, ground at z = 0, metres) and a hardpoint CSV.
Each part becomes one indexed GLB with the CAD vertices unchanged, so the
build is lossless: welding the STL's triangle soup into shared vertices and
16-bit indices is what takes 12 MB of STL to under 3 MB, not decimation.
No normals are stored; a glTF primitive without them is drawn flat-shaded.

The GLBs keep the CAD's Z-up axes, against glTF's Y-up convention, because
Foxglove treats a GLB the same way as an STL: it turns the model only when
the panel's mesh up-axis is Y-up. The layouts here set Z-up for
``orion.stl`` already, and one convention for both meshes means one setting.

Each wheel gets three materials: tyre, rim (everything inside the tyre) and
one white stripe across the tyre. At 15 m/s a wheel turns about 84 degrees
per 50 Hz frame, so the rim's five spokes alias and only a single mark
shows which way and how fast the wheel turns.

The add-on holds 25 more STLs in the same frame: per corner an upper and a
lower arm, a pushrod (a pullrod at the rear), a rocker, a damper and a tie
rod or toe link, plus the seated driver. Its CSVs give each link's joint
centres and each rocker's bore axis, which go into ``parts.json`` as the
corner's ``linkage``. Each damper is one mesh in the export; it is split
here into the body side (body, reservoir, spring and perch, chassis eye)
and the shaft side (shaft and rocker eye) by connected component, so the
two can telescope. A component goes to the shaft side when it reaches the
rocker eye. The spring stays rigid with the body.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import struct
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / 'parts'
CORNERS = ('fl', 'fr', 'rl', 'rr')
SCHEMA = 'lhr_vehicle.parts.v1'

# Linear RGB, alpha 1. The body is vehicle_viz's burnt orange.
BODY_RGB = (0.75, 0.34, 0.0)
UPRIGHT_RGB = (0.42, 0.45, 0.50)
TYRE_RGB = (0.10, 0.10, 0.11)
RIM_RGB = (0.62, 0.63, 0.66)
STRIPE_RGB = (0.95, 0.95, 0.95)
ARM_RGB = (0.20, 0.21, 0.23)
LINK_RGB = (0.55, 0.57, 0.60)
ROCKER_RGB = (0.35, 0.38, 0.45)
DAMPER_RGB = (0.80, 0.62, 0.10)
SHAFT_RGB = (0.75, 0.76, 0.78)
DRIVER_RGB = (0.15, 0.18, 0.28)

# A damper component belongs to the shaft side when it reaches this close to
# the rocker eye's centre along the damper axis.
SHAFT_REACH_M = 0.01

# A triangle belongs to the tyre when its centroid is further than this from
# the axle. The rim flange ends near 0.145 m and the tyre's inner sidewall
# starts above 0.15 m (see the radius histogram in meshes/README.md).
TYRE_INNER_RADIUS_M = 0.15
# Half the stripe's angular width, centred on the direction straight up.
STRIPE_HALF_ANGLE_DEG = 10.0


def sha256(data):
    """Hex digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def read_stl(path):
    """Return an (n, 3, 3) float32 array of triangle vertices from a binary STL."""
    raw = Path(path).read_bytes()
    count = struct.unpack('<I', raw[80:84])[0]
    if len(raw) != 84 + 50 * count:
        raise SystemExit(f'{path}: not a binary STL of {count} triangles')
    rec = np.frombuffer(raw, dtype=np.uint8, offset=84).reshape(count, 50)
    return np.frombuffer(rec[:, 12:48].tobytes(), dtype='<f4').reshape(count, 3, 3)


def weld(tri):
    """Share exactly equal vertices and drop degenerate or repeated triangles."""
    flat = np.ascontiguousarray(tri.reshape(-1, 3))
    uniq, inv = np.unique(flat.view([('v', 'V12')]).ravel(), return_inverse=True)
    pts = uniq.view('<f4').reshape(-1, 3)
    faces = inv.reshape(-1, 3).astype(np.int64)
    good = ((faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2])
            & (faces[:, 0] != faces[:, 2]))
    faces = faces[good]
    key = np.ascontiguousarray(np.sort(faces, axis=1)).view([('k', 'V24')]).ravel()
    _, first = np.unique(key, return_index=True)
    return pts, faces[np.sort(first)]


def read_hardpoints(path):
    """Return {corner: {point: (x, y, z)}} from the export's hardpoint CSV."""
    out = {corner: {} for corner in CORNERS}
    with open(path, newline='') as handle:
        for row in csv.DictReader(handle):
            corner = row['corner'].lower()
            out[corner][row['point']] = tuple(
                round(float(row[axis]), 9) for axis in ('x_m', 'y_m', 'z_m'))
    return out


def read_points(path, key_columns):
    """Return {key tuple: (x, y, z)} from one of the add-on's point CSVs."""
    out = {}
    with open(path, newline='') as handle:
        for row in csv.DictReader(handle):
            out[tuple(row[c] for c in key_columns)] = tuple(
                round(float(row[axis]), 9) for axis in ('x_m', 'y_m', 'z_m'))
    return out


def read_rocker_axes(path):
    """Return {corner: (point, unit axis)} from rocker_axes_m.csv."""
    out = {}
    with open(path, newline='') as handle:
        for row in csv.DictReader(handle):
            axis = np.array([float(row[k]) for k in ('axis_x', 'axis_y', 'axis_z')])
            axis /= np.linalg.norm(axis)
            out[row['corner'].lower()] = (
                tuple(round(float(row[k]), 9) for k in ('x_m', 'y_m', 'z_m')),
                tuple(round(float(v), 9) for v in axis))
    return out


def components(n, faces):
    """Label each vertex with its connected component's representative."""
    parent = np.arange(n)

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b, c in faces:
        ra = find(a)
        parent[find(b)] = ra
        parent[find(c)] = ra
    return np.array([find(i) for i in range(n)])


def subset(pts, faces, keep):
    """Return the vertices and re-indexed faces of the faces whose vertices are kept."""
    chosen = faces[keep[faces].all(axis=1)]
    used = np.unique(chosen)
    index = np.full(len(pts), -1, dtype=np.int64)
    index[used] = np.arange(len(used))
    return pts[used], index[chosen]


def split_damper(pts, faces, chassis_end, rocker_end):
    """Split a damper into (body side, shaft side) masks over its vertices."""
    c, d = np.asarray(chassis_end), np.asarray(rocker_end)
    length = np.linalg.norm(d - c)
    along = (pts.astype(np.float64) - c) @ ((d - c) / length)
    label = components(len(pts), faces)
    shaft = np.zeros(len(pts), dtype=bool)
    for root in np.unique(label):
        member = label == root
        if along[member].max() > length - SHAFT_REACH_M:
            shaft |= member
    return ~shaft, shaft


def axle_direction(pts, faces):
    """Return the wheel's axle as a unit vector pointing left (+y)."""
    tri = pts[faces].astype(np.float64)
    centroid = tri.mean(axis=1)
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    mean = (centroid * area[:, None]).sum(axis=0) / area.sum()
    spread = centroid - mean
    cov = (spread.T * area) @ spread / area.sum()
    # A wheel is a disc: two equal spreads in its plane, the small one on the axle.
    _, vectors = np.linalg.eigh(cov)
    axle = vectors[:, 0]
    return axle if axle[1] > 0 else -axle


def wheel_materials(pts, faces, centre, axle):
    """Label each triangle tyre (0), rim (1) or stripe (2)."""
    centroid = pts[faces].astype(np.float64).mean(axis=1) - np.asarray(centre)
    along = centroid @ axle
    radial = centroid - np.outer(along, axle)
    radius = np.linalg.norm(radial, axis=1)
    up = np.array([0.0, 0.0, 1.0])
    up = up - (up @ axle) * axle
    up /= np.linalg.norm(up)
    side = np.cross(axle, up)
    angle = np.degrees(np.arctan2(radial @ side, radial @ up))
    label = np.where(radius > TYRE_INNER_RADIUS_M, 0, 1)
    label[(label == 0) & (np.abs(angle) <= STRIPE_HALF_ANGLE_DEG)] = 2
    return label


def _pad(data, fill):
    return data + fill * (-len(data) % 4)


def glb(pts, primitives, name):
    """
    Pack one mesh as GLB bytes.

    ``primitives`` is a list of (material name, rgb, faces). They share one
    position accessor, and each gets its own index accessor and material.
    """
    big = len(pts) > 0xFFFF
    index_type, index_dtype = (5125, '<u4') if big else (5123, '<u2')
    blob = bytearray(pts.astype('<f4').tobytes())
    views = [{'buffer': 0, 'byteOffset': 0, 'byteLength': len(blob), 'target': 34962}]
    accessors = [{
        'bufferView': 0, 'componentType': 5126, 'count': len(pts), 'type': 'VEC3',
        'min': [float(v) for v in pts.min(axis=0)],
        'max': [float(v) for v in pts.max(axis=0)],
    }]
    materials, prims = [], []
    for material, rgb, faces in primitives:
        blob += b'\0' * (-len(blob) % 4)
        data = faces.astype(index_dtype).tobytes()
        views.append({'buffer': 0, 'byteOffset': len(blob), 'byteLength': len(data),
                      'target': 34963})
        blob += data
        accessors.append({'bufferView': len(views) - 1, 'componentType': index_type,
                          'count': int(faces.size), 'type': 'SCALAR'})
        materials.append({
            'name': material, 'doubleSided': True,
            'pbrMetallicRoughness': {'baseColorFactor': [*rgb, 1.0],
                                     'metallicFactor': 0.0, 'roughnessFactor': 0.9},
        })
        prims.append({'attributes': {'POSITION': 0}, 'indices': len(accessors) - 1,
                      'material': len(materials) - 1, 'mode': 4})
    blob = _pad(bytes(blob), b'\0')
    doc = {
        'asset': {'version': '2.0', 'generator': 'lhr_vehicle meshes/build_parts.py'},
        'scene': 0, 'scenes': [{'nodes': [0]}],
        'nodes': [{'mesh': 0, 'name': name}],
        'meshes': [{'name': name, 'primitives': prims}],
        'materials': materials, 'accessors': accessors, 'bufferViews': views,
        'buffers': [{'byteLength': len(blob)}],
    }
    text = _pad(json.dumps(doc, sort_keys=True, separators=(',', ':')).encode(), b' ')
    body = (struct.pack('<II', len(text), 0x4E4F534A) + text
            + struct.pack('<II', len(blob), 0x004E4942) + blob)
    return struct.pack('<III', 0x46546C67, 2, 12 + len(body)) + body


def linkage(corner, points, ends, rocker):
    """Return one corner's joint centres and rocker axis for parts.json."""
    up = corner.upper()
    steer = 'tie_rod' if corner in ('fl', 'fr') else 'toe_link'

    def end(mesh, endpoint):
        return list(ends[(f'{mesh}_{up}.stl', endpoint)])

    out = {}
    for arm in ('upper', 'lower'):
        for point in ('inboard_fore', 'inboard_aft', 'outboard'):
            value = end(f'{arm}_arm', f'{arm}_{point}')
            # The arms' joints are the hardpoint sketch's, which the first
            # export's CSV already has; the add-on must not move them.
            if tuple(value) != points[f'{arm}_{point}']:
                raise SystemExit(f'{corner} {arm}_{point}: add-on differs from the hardpoints')
            out[f'{arm}_{point}_m'] = value
    rod_end = end('pushrod', 'pushrod_arm_end')
    for rocker_side, link in (('pushrod_rocker_end', 'pushrod'),
                              ('damper_rocker_end', 'damper')):
        if end('rocker', rocker_side) != end(link, rocker_side):
            raise SystemExit(f'{corner}: the rocker and {link} disagree on {rocker_side}')
    out.update({
        'steer_link_inboard_m': end(steer, 'inboard'),
        'steer_link_outboard_m': end(steer, 'outboard'),
        'pushrod_arm_end_m': rod_end,
        'pushrod_rocker_end_m': end('pushrod', 'pushrod_rocker_end'),
        # The pushrod rides on whichever arm's ball joint is nearer: the lower
        # arm at the front, the upper at the rear, as in vehicle/vehicle.yml.
        'rod_arm': min(('upper', 'lower'), key=lambda arm: float(np.linalg.norm(
            np.subtract(rod_end, points[f'{arm}_outboard'])))),
        'rocker_axis_point_m': list(rocker[0]),
        'rocker_axis': list(rocker[1]),
        'damper_chassis_end_m': end('damper', 'damper_chassis_end'),
        'damper_rocker_end_m': end('damper', 'damper_rocker_end'),
    })
    return out


def build(raw, addon):
    """Return {file name: bytes} for every part GLB and the manifest."""
    raw, addon = Path(raw), Path(addon)
    hardpoints = read_hardpoints(raw / 'suspension_hardpoints_m.csv')
    inputs = {'suspension_hardpoints_m.csv': sha256((raw / 'suspension_hardpoints_m.csv')
                                                    .read_bytes())}
    for name in ('suspension_hardpoints_m.csv', 'link_endpoints_m.csv', 'rocker_axes_m.csv'):
        inputs[f'addon/{name}'] = sha256((addon / name).read_bytes())
    # The add-on's hardpoint CSV keeps the first export's rows and adds the
    # pushrod, damper and rocker points, which link_endpoints_m.csv also has.
    first = (raw / 'suspension_hardpoints_m.csv').read_text().splitlines()
    if (addon / 'suspension_hardpoints_m.csv').read_text().splitlines()[:len(first)] != first:
        raise SystemExit("the add-on changed the first export's hardpoint rows")
    ends = read_points(addon / 'link_endpoints_m.csv', ('mesh', 'endpoint'))
    rockers = read_rocker_axes(addon / 'rocker_axes_m.csv')
    files, parts, corners = {}, [], {}

    def emit(name, kind, corner, pts, primitives, **extra):
        data = glb(pts, primitives, name)
        files[f'{name}.glb'] = data
        parts.append({'name': name, 'kind': kind, 'corner': corner, 'file': f'{name}.glb',
                      'sha256': sha256(data), 'vertices': len(pts),
                      'triangles': int(sum(len(f) for _, _, f in primitives)), **extra})

    def add(name, kind, corner, source, primitives_of):
        stl = raw / source
        inputs[source] = sha256(stl.read_bytes())
        pts, faces = weld(read_stl(stl))
        emit(name, kind, corner, pts, primitives_of(pts, faces))
        return pts, faces

    def add_addon(source):
        stl = addon / source
        inputs[f'addon/{source}'] = sha256(stl.read_bytes())
        return weld(read_stl(stl))

    add('body', 'body', None, 'sprung_body.stl',
        lambda pts, faces: [('body', BODY_RGB, faces)])
    for corner in CORNERS:
        points = hardpoints[corner]
        centre = points['wheel_center']
        add(f'upright_{corner}', 'upright', corner, f'upright_{corner.upper()}.stl',
            lambda pts, faces: [('upright', UPRIGHT_RGB, faces)])
        stl = raw / f'wheel_{corner.upper()}.stl'
        pts, faces = weld(read_stl(stl))
        axle = axle_direction(pts, faces)
        label = wheel_materials(pts, faces, centre, axle)
        add(f'wheel_{corner}', 'wheel', corner, stl.name,
            lambda pts, faces: [(material, rgb, faces[label == i]) for i, (material, rgb)
                                in enumerate((('tyre', TYRE_RGB), ('rim', RIM_RGB),
                                              ('stripe', STRIPE_RGB)))])
        corners[corner] = {
            'wheel_center_m': list(centre),
            'axle': [round(float(v), 9) for v in axle],
            'steer_axis_m': {'upper': list(points['upper_outboard']),
                             'lower': list(points['lower_outboard'])},
            'hardpoints_m': {key: list(value) for key, value in sorted(points.items())},
        }

    for corner in CORNERS:
        up = corner.upper()
        link = linkage(corner, hardpoints[corner], ends, rockers[corner])
        corners[corner]['linkage'] = link
        steer = 'tie_rod' if corner in ('fl', 'fr') else 'toe_link'
        for kind, rgb in (('upper_arm', ARM_RGB), ('lower_arm', ARM_RGB),
                          ('pushrod', LINK_RGB), ('rocker', ROCKER_RGB), (steer, LINK_RGB)):
            pts, faces = add_addon(f'{kind}_{up}.stl')
            emit(f'{kind}_{corner}', kind, corner, pts, [(kind, rgb, faces)])
        pts, faces = add_addon(f'damper_{up}.stl')
        body, shaft = split_damper(pts, faces, link['damper_chassis_end_m'],
                                   link['damper_rocker_end_m'])
        kept = 0
        for name, kind, rgb, mask in ((f'damper_{corner}', 'damper', DAMPER_RGB, body),
                                      (f'damper_shaft_{corner}', 'damper_shaft', SHAFT_RGB,
                                       shaft)):
            side_pts, side_faces = subset(pts, faces, mask)
            kept += len(side_faces)
            emit(name, kind, corner, side_pts, [(kind, rgb, side_faces)])
        if kept != len(faces):
            raise SystemExit(f'{corner}: the damper split lost triangles')
    pts, faces = add_addon('driver_seated.stl')
    # Off unless asked for: whether the car runs with someone in it is open (#449).
    emit('driver', 'driver', None, pts, [('driver', DRIVER_RGB, faces)], optional=True)

    manifest = {
        'schema': SCHEMA,
        'frame': 'CAD: x forward, y left, z up, metres; front axle at x = 0, ground at z = 0',
        'up_axis': 'z',
        'rear_axle_x_m': corners['rl']['wheel_center_m'][0],
        'wheel_materials': {'tyre_inner_radius_m': TYRE_INNER_RADIUS_M,
                            'stripe_half_angle_deg': STRIPE_HALF_ANGLE_DEG},
        'corners': corners,
        'parts': parts,
        'inputs': dict(sorted(inputs.items())),
        'build_script_sha256': sha256(Path(__file__).read_bytes()),
    }
    files['parts.json'] = (json.dumps(manifest, indent=2, sort_keys=True) + '\n').encode()
    return files


def main():
    """Write the parts, or with --check compare a rebuild against them."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument('raw', help='the directory the first export was unzipped into')
    ap.add_argument('addon', help='the directory the add-on was unzipped into')
    ap.add_argument('--out', type=Path, default=OUT, help='where the parts go')
    ap.add_argument('--check', action='store_true',
                    help='compare a rebuild with the committed files, write nothing')
    args = ap.parse_args()
    files = build(args.raw, args.addon)
    if args.check:
        stale = [name for name, data in files.items()
                 if not (args.out / name).is_file() or (args.out / name).read_bytes() != data]
        extra = sorted({p.name for p in args.out.glob('*')} - set(files))
        for name in stale:
            print(f'stale: {name}')
        for name in extra:
            print(f'not built by this script: {name}')
        return 1 if stale or extra else 0
    args.out.mkdir(parents=True, exist_ok=True)
    total = 0
    for name, data in files.items():
        (args.out / name).write_bytes(data)
        total += len(data)
        print(f'wrote {name:16s} {len(data):>9,d} bytes')
    print(f'total {total:,d} bytes')
    return 0


if __name__ == '__main__':
    sys.exit(main())
