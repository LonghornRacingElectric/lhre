#!/usr/bin/env python3
r"""
Build the moving-part meshes in ``parts/`` from the 12/7 Orion CAD export.

Not part of the ROS package and not installed. It lives here for the same
reason as ``build_mesh.py``: an asset nobody can rebuild is an asset nobody
can correct, and ``parts/parts.json`` records the hash of this script, so
``test/test_parts.py`` fails when the script changes and the committed
assets do not.

The export is not in git. It is on SharePoint under _VMS_ > Autonomous >
CAD Exports, as ``2026-12-07-orion-viewer-meshes-r13248.zip`` (sha256
``7aef23b0b55b62a30981de69ad041dcdf73d27306fd948cf311b43267c1a0c6d``):

https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/CAD%20Exports/2026-12-07-orion-viewer-meshes-r13248.zip

Unzip it into a directory of its own; its files sit at the top level. Needs
numpy, which the ROS packages do not depend on:

    uv run --with numpy python build_parts.py <unzipped export>
    uv run --with numpy python build_parts.py <unzipped export> --check

``--check`` rebuilds in memory and compares bytes with the committed files.

The export holds nine binary STLs in one shared CAD frame (x forward, y left,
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


def build(raw):
    """Return {file name: bytes} for every part GLB and the manifest."""
    raw = Path(raw)
    hardpoints = read_hardpoints(raw / 'suspension_hardpoints_m.csv')
    inputs = {'suspension_hardpoints_m.csv': sha256((raw / 'suspension_hardpoints_m.csv')
                                                    .read_bytes())}
    files, parts, corners = {}, [], {}

    def add(name, kind, corner, source, primitives_of):
        stl = raw / source
        inputs[source] = sha256(stl.read_bytes())
        pts, faces = weld(read_stl(stl))
        data = glb(pts, primitives_of(pts, faces), name)
        files[f'{name}.glb'] = data
        parts.append({'name': name, 'kind': kind, 'corner': corner, 'file': f'{name}.glb',
                      'sha256': sha256(data), 'vertices': len(pts),
                      'triangles': int(len(faces))})
        return pts, faces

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
    ap.add_argument('raw', help='the directory the export was unzipped into')
    ap.add_argument('--out', type=Path, default=OUT, help='where the parts go')
    ap.add_argument('--check', action='store_true',
                    help='compare a rebuild with the committed files, write nothing')
    args = ap.parse_args()
    files = build(args.raw)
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
