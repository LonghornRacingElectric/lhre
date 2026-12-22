import json
import re
from dataclasses import dataclass

import numpy as np

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
IDENTITY = "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"
UV_SET = "UVMap"
TIMESTAMP = "2000-01-01T00:00:00"
NORMAL_DECIMALS = 5
UV_PROJECTION_AXIS = np.array([1.0, 2.0, 3.0]) / np.sqrt(14.0)


@dataclass(frozen=True)
class DaeMaterial:
    name: str
    color: tuple
    metallic: float
    roughness: float
    double_sided: bool = False
    alpha_mode: str = "OPAQUE"
    alpha_cutoff: float = 0.5
    texture_file: str | None = None
    # Stage 0 fields that the finish layer sets (mesh/finish.py), and the files of its maps by stage field.
    stage: dict | None = None
    maps: dict | None = None


@dataclass
class DaeMesh:
    name: str
    positions: np.ndarray
    normals: np.ndarray
    uvs: np.ndarray
    groups: list
    uvs1: np.ndarray | None = None  # UV set 1 (the livery), indexed like uvs

    @property
    def triangle_count(self):
        return sum(len(corners) for _, corners in self.groups)


def sanitize(name):
    clean = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_") or "unnamed"
    return clean if NAME.match(clean) else f"_{clean}"


def crease_normals(positions, triangles, crease_deg):
    welded, vertex = np.unique(positions + 0.0, axis=0, return_inverse=True)
    triangles = vertex.reshape(-1)[triangles]
    points = welded[triangles]
    weighted = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    length = np.linalg.norm(weighted, axis=1, keepdims=True)
    unit = np.divide(weighted, length, out=np.zeros_like(weighted), where=length > 0)

    corner_vertex = triangles.ravel()
    corner_face = np.repeat(np.arange(len(triangles)), 3)
    corners = len(corner_vertex)
    order = np.argsort(corner_vertex, kind="stable")
    sizes = np.bincount(corner_vertex, minlength=len(welded))
    starts = np.cumsum(sizes) - sizes
    repeat = sizes[corner_vertex[order]]
    left = np.repeat(order, repeat)
    within = np.arange(repeat.sum()) - np.repeat(np.cumsum(repeat) - repeat, repeat)
    right = order[np.repeat(starts[corner_vertex[order]], repeat) + within]
    face_left, face_right = corner_face[left], corner_face[right]
    cosine = np.einsum("ij,ij->i", unit[face_left], unit[face_right])
    keep = (cosine >= np.cos(np.radians(crease_deg))) | (face_left == face_right)

    total = np.zeros((corners, 3))
    smooth = np.zeros((len(welded), 3))
    for axis in range(3):
        total[:, axis] = np.bincount(left[keep], weights=weighted[face_right[keep], axis],
                                     minlength=corners)
        smooth[:, axis] = np.bincount(corner_vertex, weights=weighted[corner_face, axis],
                                      minlength=len(welded))
    total = _fallback(total, smooth[corner_vertex])
    total = _fallback(total, np.broadcast_to([0.0, 0.0, 1.0], total.shape))
    return (total / np.linalg.norm(total, axis=1, keepdims=True)).reshape(-1, 3, 3)


def _fallback(normals, replacement):
    empty = np.linalg.norm(normals, axis=1) < 1e-300
    normals[empty] = replacement[empty]
    return normals


def projected_uvs(positions):
    u = np.cross(UV_PROJECTION_AXIS, [0.0, 0.0, 1.0])
    u /= np.linalg.norm(u)
    v = np.cross(UV_PROJECTION_AXIS, u)
    return np.asarray(positions, dtype=float) @ np.stack([u, v], axis=1)


def build_mesh(name, positions, triangles, face_names, *, vertex_normals=None, uvs=None,
               crease_deg=30.0):
    if not NAME.match(name):
        raise ValueError(f"Mesh name '{name}' is not a valid name. Use letters, digits and underscores.")
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    corner_normals = crease_normals(positions, triangles, crease_deg)
    if vertex_normals is not None:
        given = np.isfinite(vertex_normals).all(axis=1)[triangles]
        corner_normals[given] = vertex_normals[triangles][given]
    rounded = np.round(corner_normals.reshape(-1, 3), NORMAL_DECIMALS) + 0.0
    normals, normal_index = np.unique(rounded, axis=0, return_inverse=True)
    if uvs is None:
        uvs = projected_uvs(positions)
    corners = np.stack([triangles, normal_index.reshape(-1, 3), triangles], axis=2)
    face_names = np.asarray(face_names)
    groups = [(material, corners[face_names == material]) for material in sorted(set(face_names.tolist()))]
    return DaeMesh(name, np.asarray(positions, dtype=float), normals, uvs, groups)


def _floats(values, digits):
    pattern = f"%.{digits}g"
    return " ".join([pattern % v for v in (np.asarray(values, dtype=float).ravel() + 0.0).tolist()])


def _ints(values):
    return " ".join(map(str, np.asarray(values).ravel().tolist()))


def _source(mesh_id, kind, values, digits, params):
    array_id = f"{mesh_id}-{kind}-array"
    lines = [f'        <source id="{mesh_id}-{kind}">',
             f'          <float_array id="{array_id}" count="{values.size}">{_floats(values, digits)}</float_array>',
             "          <technique_common>",
             f'            <accessor source="#{array_id}" count="{len(values)}" stride="{len(params)}">']
    lines += [f'              <param name="{p}" type="float"/>' for p in params]
    lines += ["            </accessor>", "          </technique_common>", "        </source>"]
    return lines


def _effect(material):
    lines = [f'    <effect id="{material.name}-effect">', "      <profile_COMMON>"]
    if material.texture_file:
        lines += [f'        <newparam sid="{material.name}-surface">',
                  f'          <surface type="2D"><init_from>{material.name}-image</init_from></surface>',
                  "        </newparam>",
                  f'        <newparam sid="{material.name}-sampler">',
                  f"          <sampler2D><source>{material.name}-surface</source></sampler2D>",
                  "        </newparam>"]
        diffuse = f'<texture texture="{material.name}-sampler" texcoord="{UV_SET}"/>'
    else:
        diffuse = f'<color sid="diffuse">{_floats(material.color, 6)}</color>'
    lines += ['        <technique sid="common">', "          <lambert>",
              f"            <diffuse>{diffuse}</diffuse>",
              "          </lambert>", "        </technique>", "      </profile_COMMON>", "    </effect>"]
    return lines


def write_dae(meshes, materials):
    by_name = {material.name: material for material in materials}
    used = sorted({name for mesh in meshes for name, _ in mesh.groups})
    for name in used:
        if not NAME.match(name):
            raise ValueError(f"Material name '{name}' is not a valid name.")
        if name not in by_name:
            raise ValueError(f"Material '{name}' is used by a mesh but not defined.")
    used = [by_name[name] for name in used]
    lines = ['<?xml version="1.0" encoding="utf-8"?>',
             '<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">',
             "  <asset>",
             f"    <created>{TIMESTAMP}</created>",
             f"    <modified>{TIMESTAMP}</modified>",
             '    <unit name="meter" meter="1"/>',
             "    <up_axis>Z_UP</up_axis>",
             "  </asset>"]
    textured = [m for m in used if m.texture_file]
    if textured:
        lines.append("  <library_images>")
        for m in textured:
            lines += [f'    <image id="{m.name}-image" name="{m.name}-image">',
                      f"      <init_from>{m.texture_file}</init_from>", "    </image>"]
        lines.append("  </library_images>")
    lines.append("  <library_effects>")
    for m in used:
        lines += _effect(m)
    lines += ["  </library_effects>", "  <library_materials>"]
    for m in used:
        lines += [f'    <material id="{m.name}-material" name="{m.name}">',
                  f'      <instance_effect url="#{m.name}-effect"/>', "    </material>"]
    lines += ["  </library_materials>", "  <library_geometries>"]
    for mesh in meshes:
        lines += _geometry(mesh)
    lines += ["  </library_geometries>", "  <library_visual_scenes>",
              '    <visual_scene id="Scene" name="Scene">']
    for mesh in meshes:
        lines += _node(mesh)
    lines += ["    </visual_scene>", "  </library_visual_scenes>",
              '  <scene>', '    <instance_visual_scene url="#Scene"/>', "  </scene>", "</COLLADA>"]
    return "\n".join(lines) + "\n"


def _geometry(mesh):
    mesh_id = f"{mesh.name}-mesh"
    lines = [f'    <geometry id="{mesh_id}" name="{mesh.name}">', "      <mesh>"]
    lines += _source(mesh_id, "positions", mesh.positions, 7, "XYZ")
    lines += _source(mesh_id, "normals", mesh.normals, NORMAL_DECIMALS + 1, "XYZ")
    lines += _source(mesh_id, "map-0", mesh.uvs, 6, "ST")
    if mesh.uvs1 is not None:
        lines += _source(mesh_id, "map-1", mesh.uvs1, 6, "ST")
    lines += [f'        <vertices id="{mesh_id}-vertices">',
              f'          <input semantic="POSITION" source="#{mesh_id}-positions"/>',
              "        </vertices>"]
    for material, corners in mesh.groups:
        lines += [f'        <triangles material="{material}-material" count="{len(corners)}">',
                  f'          <input semantic="VERTEX" source="#{mesh_id}-vertices" offset="0"/>',
                  f'          <input semantic="NORMAL" source="#{mesh_id}-normals" offset="1"/>',
                  f'          <input semantic="TEXCOORD" source="#{mesh_id}-map-0" offset="2" set="0"/>',
                  *([f'          <input semantic="TEXCOORD" source="#{mesh_id}-map-1" offset="2" set="1"/>']
                    if mesh.uvs1 is not None else []),
                  f"          <p>{_ints(corners)}</p>",
                  "        </triangles>"]
    lines += ["      </mesh>", "    </geometry>"]
    return lines


def _node(mesh):
    lines = [f'      <node id="{mesh.name}" name="{mesh.name}" type="NODE">',
             f'        <matrix sid="transform">{IDENTITY}</matrix>',
             f'        <instance_geometry url="#{mesh.name}-mesh" name="{mesh.name}">',
             "          <bind_material>", "            <technique_common>"]
    for material, _ in mesh.groups:
        lines += [f'              <instance_material symbol="{material}-material" target="#{material}-material">',
                  f'                <bind_vertex_input semantic="{UV_SET}" input_semantic="TEXCOORD" input_set="0"/>',
                  *(['                <bind_vertex_input semantic="UV2" input_semantic="TEXCOORD" input_set="1"/>']
                    if mesh.uvs1 is not None else []),
                  "              </instance_material>"]
    lines += ["            </technique_common>", "          </bind_material>",
              "        </instance_geometry>", "      </node>"]
    return lines


def materials_json(materials, vehicle):
    entries = {}
    for m in sorted(materials, key=lambda item: item.name):
        stage = {"baseColorFactor": list(m.color), "metallicFactor": m.metallic,
                 "roughnessFactor": m.roughness}
        entry = {"name": m.name, "mapTo": m.name, "class": "Material", "Stages": [stage, {}, {}, {}],
                 "dynamicCubemap": True, "materialTag0": "beamng", "materialTag1": "vehicle",
                 "version": 1.5}
        if m.texture_file:
            stage["baseColorMap"] = f"/vehicles/{vehicle}/{m.texture_file}"
        stage.update(m.stage or {})
        stage.update({key: f"/vehicles/{vehicle}/{file}" for key, file in (m.maps or {}).items()})
        if m.double_sided:
            entry["doubleSided"] = True
        if m.alpha_mode == "BLEND":
            # Sorted glass, as the stock vehicle glass has it (etk800_glass): premultiplied alpha keeps the
            # reflections at full strength on a clear pane, and the pane casts no shadow on what is behind it.
            entry.update(translucent=True, translucentBlendOp="PreMulAlpha", translucentRecvShadows=True,
                         castShadows=False)
            stage["opacityFactor"] = m.color[3]
        elif m.alpha_mode == "MASK":
            entry["alphaTest"] = True
            entry["alphaRef"] = round(m.alpha_cutoff * 255)
        entries[m.name] = entry
    return json.dumps(entries, indent=2, sort_keys=True) + "\n"
