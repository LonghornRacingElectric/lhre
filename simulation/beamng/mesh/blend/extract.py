import argparse
import json
import math
import sys
import time
from pathlib import Path

import bpy
import numpy as np


def blender_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser(prog="extract.py")
    p.add_argument("modes", nargs="+", choices=["inventory", "cutaway", "render", "build", "closeup"])
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--plan", type=Path, help="plan.json from `python -m beamng.mesh.blend plan` (build mode)")
    p.add_argument("--frame", type=int, default=0)
    p.add_argument("--import", dest="import_path", type=Path, nargs="+",
                   help="one or more .glb or .gltf files to import into an empty scene")
    p.add_argument("--zup", action="store_true", help="the imported files are Z-up, as the build exports its parts")
    p.add_argument("--svn", type=Path, help="svn_parts.glb from `python -m beamng.mesh.blend svn`, added to the scene")
    p.add_argument("--renders", type=Path, help="folder for render mode PNGs (default: <out>/renders)")
    p.add_argument("--hide", nargs="*", default=["Plane", "Plane.002"], help="objects to keep hidden in render mode")
    p.add_argument("--views", nargs="*", help="render only these views (default: all, plus the hidden-objects image)")
    p.add_argument("--suffix", default="", help="text added to render file names")
    p.add_argument("--centre-y", type=float, default=0.712675, help="scene y of the car centreline (cutaway mode)")
    p.add_argument("--cameras", type=Path, help="closeup mode: JSON of named views in the vehicle frame")
    p.add_argument("--hide-chain", help="closeup mode: hide the objects whose name or parent chain matches this regex")
    p.add_argument("--engine", choices=["eevee", "workbench", "cycles"], default="eevee", help="closeup mode renderer")
    p.add_argument("--livery", type=Path, help="closeup mode: UV1 of the livery faces, from beamng.mesh.blend.thumbnail")
    return p.parse_args(argv)


def log(msg):
    print(f"[extract {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def parent_chain(obj):
    names = []
    p = obj.parent
    while p is not None:
        names.append(p.name)
        p = p.parent
    return names


def mesh_triangles(mesh):
    n = len(mesh.polygons)
    if n == 0:
        return 0
    loops = np.empty(n, dtype=np.int32)
    mesh.polygons.foreach_get("loop_total", loops)
    return int((loops - 2).sum())


def world_bounds(obj):
    m = np.array(obj.matrix_world)
    corners = np.array([list(c) + [1.0] for c in obj.bound_box])
    w = corners @ m.T
    return w[:, :3].min(axis=0).tolist(), w[:, :3].max(axis=0).tolist()


def modifier_info(mod):
    info = {"type": mod.type, "render": mod.show_render, "viewport": mod.show_viewport}
    if mod.type == "BOOLEAN":
        info.update(operation=mod.operation, operand=mod.operand_type,
                    object=mod.object.name if mod.object else None,
                    collection=mod.collection.name if mod.collection else None)
    elif mod.type == "NODES":
        group = mod.node_group
        info.update(group=group.name if group else None,
                    library=group.library.filepath if group is not None and group.library else None)
    elif hasattr(mod, "target"):
        info["target"] = mod.target.name if mod.target else None
    return info


def socket_value(node, name):
    s = node.inputs.get(name)
    if s is None:
        return None
    if s.is_linked:
        return "linked"
    v = s.default_value
    try:
        return [round(float(x), 4) for x in v]
    except TypeError:
        return round(float(v), 4)


def material_info(mat):
    info = {"users": mat.users, "viewport": [round(x, 4) for x in mat.diffuse_color], "images": []}
    tree = getattr(mat, "node_tree", None)
    if tree is None:
        return info
    for node in tree.nodes:
        if node.type == "BSDF_PRINCIPLED" and "principled" not in info:
            info["principled"] = {k: socket_value(node, k) for k in
                                  ("Base Color", "Metallic", "Roughness", "Alpha", "Emission Strength", "Transmission Weight")}
        elif node.type == "TEX_IMAGE" and node.image is not None:
            img = node.image
            path = bpy.path.abspath(img.filepath) if img.filepath else ""
            info["images"].append({"name": img.name, "path": path, "packed": img.packed_file is not None,
                                   "exists": bool(path) and Path(path).exists()})
        elif node.type == "EMISSION":
            info["emission_node"] = True
    return info


def fcurve_paths(obj):
    ad = obj.animation_data
    if ad is None or ad.action is None:
        return []
    fcurves = []
    try:
        from bpy_extras import anim_utils
        bag = anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)
        fcurves = list(bag.fcurves) if bag else []
    except (ImportError, AttributeError):
        fcurves = list(getattr(ad.action, "fcurves", []))
    return sorted({fc.data_path for fc in fcurves})


def view_hidden(obj, view_layer):
    try:
        return obj.hide_get(view_layer=view_layer)
    except RuntimeError:
        return None


def layer_collections(lc, path, out):
    col = lc.collection
    out.append({"path": "/".join(path + [col.name]), "exclude": lc.exclude, "layer_hide_viewport": lc.hide_viewport,
                "hide_viewport": col.hide_viewport, "hide_render": col.hide_render,
                "objects": len(col.objects), "library": col.library.filepath if col.library else None})
    for child in lc.children:
        layer_collections(child, path + [col.name], out)


def scale_of(matrix):
    m = np.array(matrix)[:3, :3]
    return [round(float(np.linalg.norm(m[:, i])), 5) for i in range(3)]


def inventory(args):
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    samples = sorted({args.frame, 1788, scene.frame_end})
    hidden_at = {}
    for f in samples:
        scene.frame_set(f)
        dg = bpy.context.evaluated_depsgraph_get()
        for obj in scene.objects:
            ev = obj.evaluated_get(dg)
            s = scale_of(ev.matrix_world)
            try:
                visible = obj.visible_get()
            except RuntimeError:
                visible = None
            hidden_at.setdefault(obj.name, {})[f] = {"render": ev.hide_render, "viewport": ev.hide_viewport,
                                                     "visible": visible, "min_scale": min(s)}
        log(f"sampled frame {f}")
    scene.frame_set(args.frame)
    dg = bpy.context.evaluated_depsgraph_get()
    in_scene = {o.name for o in scene.objects}
    objects = []
    for obj in sorted(bpy.data.objects, key=lambda o: o.name):
        rec = {
            "name": obj.name,
            "type": obj.type,
            "in_scene": obj.name in in_scene,
            "parents": parent_chain(obj),
            "collections": sorted(c.name for c in obj.users_collection),
            "hide_viewport": obj.hide_viewport,
            "hide_render": obj.hide_render,
            "hide_view_layer": view_hidden(obj, view_layer),
            "library": obj.library.filepath if obj.library else None,
            "anim": fcurve_paths(obj),
            "constraints": [c.type for c in obj.constraints],
            "frames": hidden_at.get(obj.name, {}),
        }
        if obj.instance_type != "NONE":
            rec["instance"] = [obj.instance_type, obj.instance_collection.name if obj.instance_collection else None]
        ev = obj.evaluated_get(dg) if obj.name in in_scene else obj
        rec["scale"] = scale_of(ev.matrix_world)
        if obj.type == "MESH":
            lo, hi = world_bounds(ev)
            rec.update({
                "data": obj.data.name,
                "tris": mesh_triangles(obj.data),
                "uv": len(obj.data.uv_layers) > 0,
                "materials": [s.material.name if s.material else None for s in obj.material_slots],
                "modifiers": [modifier_info(m) for m in obj.modifiers],
                "min": [round(x, 5) for x in lo],
                "max": [round(x, 5) for x in hi],
            })
        else:
            rec["origin"] = [round(x, 5) for x in ev.matrix_world.translation]
        objects.append(rec)
    mats = {m.name: material_info(m) for m in sorted(bpy.data.materials, key=lambda m: m.name) if m.users}
    images = [{"name": i.name, "path": bpy.path.abspath(i.filepath) if i.filepath else "",
               "packed": i.packed_file is not None, "size": list(i.size)} for i in bpy.data.images]
    layers = {}
    for vl in scene.view_layers:
        rows = []
        layer_collections(vl.layer_collection, [], rows)
        layers[vl.name] = {"use": vl.use, "collections": rows}
    out = {"source": bpy.data.filepath or ", ".join(map(str, args.import_path or [])), "frame": args.frame, "samples": samples, "blender": bpy.app.version_string,
           "unit_scale": scene.unit_settings.scale_length, "frame_range": [scene.frame_start, scene.frame_end],
           "scenes": {s.name: len(s.objects) for s in bpy.data.scenes},
           "libraries": [{"path": lib.filepath, "exists": Path(bpy.path.abspath(lib.filepath)).exists()}
                         for lib in bpy.data.libraries],
           "view_layers": layers, "objects": objects, "materials": mats, "images": images}
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "inventory.json"
    path.write_text(json.dumps(out, indent=1), encoding="utf-8")
    tris = sum(o.get("tris", 0) for o in objects)
    log(f"wrote {path}: {len(objects)} objects, {tris} triangles, {len(mats)} materials in use")


def originally_hidden(scene, view_layer):
    hidden = set()
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        try:
            shown = obj.visible_get(view_layer=view_layer)
        except RuntimeError:
            shown = False
        if not shown or obj.hide_render or min(scale_of(obj.matrix_world)) < 1e-6:
            hidden.add(obj.name)
    return hidden


def unhide_all(scene, view_layer):
    def walk(lc):
        lc.exclude = False
        lc.hide_viewport = False
        lc.collection.hide_viewport = False
        lc.collection.hide_render = False
        for child in lc.children:
            walk(child)

    walk(view_layer.layer_collection)
    for obj in scene.objects:
        ad = obj.animation_data
        if ad is not None and ad.action is not None:
            try:
                from bpy_extras import anim_utils
                bag = anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)
                fcurves = bag.fcurves if bag else None
            except (ImportError, AttributeError):
                fcurves = getattr(ad.action, "fcurves", None)
            if fcurves is not None:
                for fc in [fc for fc in fcurves if fc.data_path.startswith("hide_")]:
                    fcurves.remove(fc)
        obj.hide_viewport = False
        obj.hide_render = False
        try:
            obj.hide_set(False, view_layer=view_layer)
        except RuntimeError:
            pass


def car_bounds(objs):
    centres = np.array([(np.array(o.bound_box).mean(axis=0) @ np.array(o.matrix_world)[:3, :3].T)
                        + np.array(o.matrix_world.translation) for o in objs])
    med = np.median(centres, axis=0)
    keep = [o for o, c in zip(objs, centres, strict=True) if np.linalg.norm(c - med) < 5.0]
    lo = np.full(3, np.inf)
    hi = np.full(3, -np.inf)
    for o in keep:
        a, b = world_bounds(o)
        lo = np.minimum(lo, a)
        hi = np.maximum(hi, b)
    return lo, hi, len(objs) - len(keep)


def guess_axes(objs, lo, hi):
    ext = hi - lo
    length = int(np.argmax(ext))
    tires = [o for o in objs if any(s.material and s.material.name == "Tire" for s in o.material_slots)]
    rest = [i for i in range(3) if i != length]
    if tires:
        t_lo, t_hi = world_bounds(tires[0])
        lateral = rest[int(np.argmin([t_hi[i] - t_lo[i] for i in rest]))]
        up = [i for i in rest if i != lateral][0]
        wheel_centre = np.mean([np.add(*world_bounds(t)) / 2 for t in tires], axis=0)
        sign = 1.0 if hi[up] - wheel_centre[up] > wheel_centre[up] - lo[up] else -1.0
    else:
        up = rest[int(np.argmin([ext[i] for i in rest]))]
        sign = 1.0
    return length, up, sign, len(tires)


def place_camera(cam, centre, radius, direction, image_up):
    from mathutils import Matrix, Vector
    dist = radius / np.sin(cam.data.angle / 2) * 1.02
    d = np.asarray(direction, dtype=float)
    d /= np.linalg.norm(d)
    cam.location = Vector((centre + d * dist).tolist())
    y = np.asarray(image_up, dtype=float)
    y = y - d * y.dot(d)
    y /= np.linalg.norm(y)
    x = np.cross(y, d)
    cam.matrix_world = Matrix.Translation(cam.location) @ Matrix(np.column_stack([x, y, d]).tolist()).to_4x4()
    cam.data.clip_start = 0.01
    cam.data.clip_end = dist * 4


def material_colors():
    for mat in bpy.data.materials:
        tree = getattr(mat, "node_tree", None)
        if tree is None:
            continue
        for node in tree.nodes:
            if node.type == "BSDF_PRINCIPLED":
                s = node.inputs.get("Base Color")
                if s is not None and not s.is_linked:
                    c = s.default_value
                    mat.diffuse_color = (c[0], c[1], c[2], 1.0)
                elif s is not None:
                    mat.diffuse_color = (0.06, 0.06, 0.07, 1.0)
                break


def render(args):
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    scene.frame_set(args.frame)
    hidden = originally_hidden(scene, view_layer)
    log(f"{len(hidden)} mesh objects hidden in the source at frame {args.frame}")
    unhide_all(scene, view_layer)
    for name in args.hide:
        obj = bpy.data.objects.get(name)
        if obj is not None:
            obj.hide_render = True
            obj.hide_viewport = True
    cut = [o.name for o in scene.objects if disable_cutters(o, set(args.hide))]
    log(f"disabled Boolean modifiers that use hidden cutters on {len(cut)} objects")
    scene.frame_set(args.frame)
    meshes = [o for o in scene.objects if o.type == "MESH" and not o.hide_render
              and max(np.subtract(*world_bounds(o)[::-1])) < 20.0]
    lo, hi, outliers = car_bounds(meshes)
    length, up, sign, n_tires = guess_axes(meshes, lo, hi)
    centre = (lo + hi) / 2
    radius = float(np.linalg.norm(hi - lo) / 2)
    log(f"car bounds {lo.round(3)} .. {hi.round(3)}, {outliers} far objects left out of framing, "
        f"length axis {'XYZ'[length]}, up {'+' if sign > 0 else '-'}{'XYZ'[up]}, {n_tires} tire objects")
    lat = 3 - length - up
    e_len = np.eye(3)[length]
    e_up = np.eye(3)[up] * sign
    e_lat = np.eye(3)[lat]
    views = {
        f"q34_from_plus{'XYZ'[length]}": (e_len + 0.8 * e_lat + 0.5 * e_up, e_up),
        f"q34_from_minus{'XYZ'[length]}": (-e_len + 0.8 * e_lat + 0.5 * e_up, e_up),
        "side": (e_lat + 0.05 * e_up, e_up),
        "top": (e_up, e_lat),
    }
    outdir = args.renders or args.out / "renders"
    outdir.mkdir(parents=True, exist_ok=True)
    cam_data = bpy.data.cameras.new("lhr_render_cam")
    cam_data.lens = 50
    cam = bpy.data.objects.new("lhr_render_cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    r = scene.render
    r.engine = "BLENDER_WORKBENCH"
    r.resolution_x, r.resolution_y, r.resolution_percentage = 1600, 1000, 100
    if hasattr(r.image_settings, "media_type"):
        r.image_settings.media_type = "IMAGE"
    r.image_settings.file_format = "PNG"
    shading = scene.display.shading
    shading.light = "STUDIO"
    shading.color_type = "MATERIAL"
    shading.show_cavity = True
    shading.show_object_outline = False
    if scene.world is None:
        scene.world = bpy.data.worlds.new("lhr_render_world")
    scene.world.color = (0.92, 0.92, 0.94)
    material_colors()
    paths = []
    for name, (d, image_up) in views.items():
        if args.views and name not in args.views:
            continue
        place_camera(cam, centre, radius, d, image_up)
        path = outdir / f"orion_{name}{args.suffix}.png"
        r.filepath = str(path)
        r.film_transparent = False
        bpy.ops.render.render(write_still=True)
        paths.append(path)
        log(f"rendered {path}")
    if hidden and not args.views:
        paths.append(render_hidden(scene, cam, centre, radius, next(iter(views.values())), hidden, outdir))
    return paths


def render_engine(name):
    # Blender 5 lists only EEVEE in the static enum, though Cycles and Workbench work. So try each name.
    r = bpy.context.scene.render
    for ident in {"eevee": ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"), "workbench": ("BLENDER_WORKBENCH",),
                  "cycles": ("CYCLES",)}[name]:
        try:
            r.engine = ident
            return ident
        except TypeError:
            continue
    raise SystemExit(f"this Blender has no {name} renderer")


def base_name(name):
    # Each imported GLB brings its own copy of a material, so Blender names the copies carbon.001 and so on.
    import re
    return re.sub(r"\.\d{3}$", "", name)


def livery_layers(path):
    """UV1 on the livery faces, and a skin layer on the livery materials. Returns a function that shows a skin.

    The UV1 file has the corners and UV1 of each livery face of each part GLB, as the mesh build gives them. Each
    Blender face takes the UV1 of the face with the nearest centre, and each corner the UV of the nearest corner.
    """
    from mathutils import kdtree
    data = np.load(path)
    targets = {str(m) for m in data["materials"]}
    clear = data["clear"].astype(np.float32)
    misses, done = 0, set()
    for obj in bpy.context.scene.objects:
        slots = [i for i, s in enumerate(obj.material_slots) if s.material and base_name(s.material.name) in targets]
        if obj.type != "MESH" or not slots or obj.data.name in done:
            continue
        done.add(obj.data.name)
        me = obj.data
        co = np.empty(len(me.vertices) * 3)
        me.vertices.foreach_get("co", co)
        m = np.array(obj.matrix_world)
        co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
        loops = np.empty(len(me.loops), dtype=np.int64)
        me.loops.foreach_get("vertex_index", loops)
        start, total, mat = (np.empty(len(me.polygons), dtype=np.int64) for _ in range(3))
        me.polygons.foreach_get("loop_start", start)
        me.polygons.foreach_get("loop_total", total)
        me.polygons.foreach_get("material_index", mat)
        uv = np.tile(clear, (len(me.loops), 1))
        want = (total == 3) & np.isin(mat, slots)
        key = f"corners__{obj.get('lhr_source')}"
        if want.any() and key in data:
            ref, ref_uv = data[key].astype(float), data[key.replace("corners__", "uv__")]
            tree = kdtree.KDTree(len(ref))
            for i, c in enumerate(ref.mean(axis=1)):
                tree.insert(c, i)
            tree.balance()
            li = start[want][:, None] + np.arange(3)
            corners = co[loops[li]]
            found = [tree.find(c) for c in corners.mean(axis=1)]
            index = np.array([f[1] for f in found])
            ok = np.array([f[2] for f in found]) < 1e-4
            near = np.linalg.norm(corners[:, :, None, :] - ref[index][:, None, :, :], axis=-1).argmin(axis=2)
            uv[li[ok]] = np.take_along_axis(ref_uv[index], near[..., None], axis=1)[ok]
            misses += int((~ok).sum())
        render = [layer.active_render for layer in me.uv_layers]
        me.uv_layers.new(name="UV1").data.foreach_set("uv", uv.ravel())
        for layer, active in zip(me.uv_layers, render, strict=False):
            layer.active_render = active
    log(f"UV1 on {len(done)} meshes, {misses} livery faces without a match")
    layers, images = [], {}
    for mat in bpy.data.materials:
        if base_name(mat.name) not in targets or not mat.use_nodes:
            continue
        nt = mat.node_tree
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            continue
        base = bsdf.inputs["Base Color"]
        uvmap = nt.nodes.new("ShaderNodeUVMap")
        uvmap.uv_map = "UV1"
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.extension = "CLIP"
        on = nt.nodes.new("ShaderNodeValue")
        fac = nt.nodes.new("ShaderNodeMath")
        fac.operation = "MULTIPLY"
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        sockets = {s.identifier: s for s in mix.inputs}
        if base.is_linked:
            nt.links.new(base.links[0].from_socket, sockets["A_Color"])
        else:
            sockets["A_Color"].default_value = base.default_value
        nt.links.new(uvmap.outputs["UV"], tex.inputs["Vector"])
        nt.links.new(tex.outputs["Alpha"], fac.inputs[0])
        nt.links.new(on.outputs[0], fac.inputs[1])
        nt.links.new(fac.outputs[0], sockets["Factor_Float"])
        nt.links.new(tex.outputs["Color"], sockets["B_Color"])
        nt.links.new(next(s for s in mix.outputs if s.identifier == "Result_Color"), base)
        layers.append((tex, on))

    def show(skin):
        # skin is the RGBA atlas of one skin, or None for plain carbon.
        if skin and skin not in images:
            images[skin] = bpy.data.images.load(skin)
            images[skin].alpha_mode = "STRAIGHT"
        for tex, on in layers:
            tex.image = images.get(skin)
            on.outputs[0].default_value = 1.0 if skin else 0.0
    return show


def shadow_floor(scene):
    """A floor under the lowest visible mesh that shows only the shadows on it (Cycles)."""
    from mathutils import Vector
    lowest = min((obj.matrix_world @ Vector(c)).z for obj in scene.objects
                 if obj.type == "MESH" and not obj.hide_render for c in obj.bound_box)
    me = bpy.data.meshes.new("lhr_shadow_floor")
    me.from_pydata([(-30, -30, lowest), (30, -30, lowest), (30, 30, lowest), (-30, 30, lowest)], [], [(0, 1, 2, 3)])
    floor = bpy.data.objects.new("lhr_shadow_floor", me)
    floor.is_shadow_catcher = True
    scene.collection.objects.link(floor)
    return floor


def closeup(args):
    import re

    from mathutils import Matrix, Vector
    spec = json.loads(args.cameras.read_text(encoding="utf-8"))
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    scene.frame_set(args.frame)
    unhide_all(scene, view_layer)
    hide = set(args.hide)
    rx = re.compile(args.hide_chain) if args.hide_chain else None
    for obj in scene.objects:
        if obj.name in hide or (rx and obj.type == "MESH" and any(rx.search(x) for x in [obj.name, *parent_chain(obj)])):
            obj.hide_render = True
            obj.hide_viewport = True
    for obj in scene.objects:
        disable_cutters(obj, hide)
    scene.frame_set(args.frame)
    # The views are in the vehicle frame. The scene is the vehicle frame moved by scene_offset.
    offset = np.asarray(spec["scene_offset"], dtype=float)
    r = scene.render
    r.engine = render_engine(args.engine)
    r.resolution_x, r.resolution_y, r.resolution_percentage = spec.get("size", [1600, 1000]) + [100]
    if hasattr(r.image_settings, "media_type"):
        r.image_settings.media_type = "IMAGE"
    r.image_settings.file_format = "PNG"
    r.film_transparent = False
    if args.engine == "cycles":
        scene.cycles.samples = 96
        scene.cycles.use_denoising = True
    elif args.engine == "workbench":
        scene.display.shading.light = "STUDIO"
        scene.display.shading.color_type = "MATERIAL"
        scene.display.shading.show_cavity = True
        material_colors()
    if "world" in spec:
        # The render scene's world is a coloured backdrop that tints every surface.
        world = bpy.data.worlds.new("lhr_closeup_world")
        world.use_nodes = True
        bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
        bg.inputs["Color"].default_value = (*spec["world"], 1.0)
        bg.inputs["Strength"].default_value = spec.get("world_strength", 1.0)
        world.color = spec["world"]
        scene.world = world
    if "sun" in spec:
        # elevation and azimuth in deg (azimuth from +x toward +y), strength in W/m^2
        el, az, strength = (math.radians(spec["sun"][0]), math.radians(spec["sun"][1]), spec["sun"][2])
        sun = bpy.data.objects.new("lhr_closeup_sun", bpy.data.lights.new("lhr_closeup_sun", "SUN"))
        sun.data.energy = strength
        towards = Vector((math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)))
        sun.rotation_euler = towards.to_track_quat("Z", "Y").to_euler()
        scene.collection.objects.link(sun)
    if "view_transform" in spec:
        scene.view_settings.view_transform = spec["view_transform"]
    if spec.get("transparent"):
        # The vehicle selector tiles go on a backdrop later. The render keeps the car and its shadow on the floor.
        r.film_transparent = True
        r.image_settings.color_mode = "RGBA"
        shadow_floor(scene)
    show_skin = livery_layers(args.livery) if args.livery else None
    cam = bpy.data.objects.new("lhr_closeup_cam", bpy.data.cameras.new("lhr_closeup_cam"))
    scene.collection.objects.link(cam)
    scene.camera = cam
    fill = bpy.data.objects.new("lhr_closeup_fill", bpy.data.lights.new("lhr_closeup_fill", "AREA"))
    scene.collection.objects.link(fill)
    fill.data.size = 0.6
    hidden = {obj.name: obj.hide_render for obj in scene.objects}
    outdir = args.renders or args.out / "renders"
    outdir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, v in spec["views"].items():
        eye = np.asarray(v["eye"], dtype=float) + offset
        target = np.asarray(v["target"], dtype=float) + offset
        d = eye - target
        d /= np.linalg.norm(d)
        y = np.array([0.0, 0.0, 1.0]) - d * d[2]
        y /= np.linalg.norm(y)
        x = np.cross(y, d)
        rot = Matrix(np.column_stack([x, y, d]).tolist()).to_4x4()
        cam.matrix_world = Matrix.Translation(Vector(eye.tolist())) @ rot
        cam.data.lens = v.get("lens", 45)
        cam.data.clip_start = 0.01
        cam.data.clip_end = 50
        # A soft light just above the camera, so the black cockpit parts show their shape.
        fill.matrix_world = Matrix.Translation(Vector((eye + [0, 0, 0.25]).tolist())) @ rot
        fill.data.energy = v.get("fill_w", 40.0)
        # A config without a part leaves out the meshes of that part's GLBs, for example the side wings.
        drop = set(v.get("hide_sources", []))
        for obj in scene.objects:
            obj.hide_render = hidden.get(obj.name, False) or obj.get("lhr_source") in drop
        if show_skin:
            show_skin(v.get("skin"))
        path = outdir / f"{spec.get('prefix', '')}{name}.png"
        r.filepath = str(path)
        bpy.ops.render.render(write_still=True)
        paths.append(path)
        log(f"rendered {path}")
    return paths


def render_hidden(scene, cam, centre, radius, view, hidden, outdir):
    shading = scene.display.shading
    shading.color_type = "OBJECT"
    shading.show_cavity = False
    place_camera(cam, centre, radius, *view)
    r = scene.render
    shown = [o for o in scene.objects if o.type == "MESH" and not o.hide_render]
    for o in shown:
        o.color = (0.75, 0.75, 0.78, 1.0)
    base = outdir / "_base.png"
    r.filepath = str(base)
    bpy.ops.render.render(write_still=True)
    for o in shown:
        if o.name not in hidden:
            o.hide_render = True
        else:
            o.color = (0.9, 0.05, 0.05, 1.0)
    over = outdir / "_hidden.png"
    r.filepath = str(over)
    r.film_transparent = True
    r.image_settings.color_mode = "RGBA"
    bpy.ops.render.render(write_still=True)
    r.film_transparent = False
    r.image_settings.color_mode = "RGB"
    for o in shown:
        o.hide_render = False

    def pixels(path):
        img = bpy.data.images.load(str(path))
        px = np.empty(len(img.pixels), dtype=np.float32)
        img.pixels.foreach_get(px)
        w, h = img.size
        bpy.data.images.remove(img)
        return px.reshape(h, w, 4), w, h

    a, w, h = pixels(base)
    b, _, _ = pixels(over)
    faint = a[..., :3] * 0.35 + 0.65
    alpha = b[..., 3:4]
    rgb = faint * (1 - alpha) + b[..., :3] * alpha
    out_img = bpy.data.images.new("lhr_hidden", w, h, alpha=False)
    out_img.pixels.foreach_set(np.concatenate([rgb, np.ones((h, w, 1), np.float32)], axis=2).ravel())
    path = outdir / "orion_hidden_in_red.png"
    out_img.filepath_raw = str(path)
    out_img.file_format = "PNG"
    out_img.save()
    base.unlink()
    over.unlink()
    log(f"rendered {path} ({len(hidden)} hidden objects in red)")
    return path


def geometry():
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import geometry as g
    return g


def bake_texture(spec, path):
    scene = bpy.context.scene
    mat = bpy.data.materials[spec["from"]].copy()
    uv = mat.node_tree.nodes.new("ShaderNodeTexCoord")
    for node in [n for n in mat.node_tree.nodes if n.type == "TEX_CHECKER"]:
        node.inputs["Scale"].default_value = spec["checker_scale"]
        mat.node_tree.links.new(uv.outputs["UV"], node.inputs["Vector"])
    img = bpy.data.images.new("lhr_bake", spec["px"], spec["px"], alpha=False)
    tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
    tex.image = img
    mat.node_tree.nodes.active = tex
    me = bpy.data.meshes.new("lhr_bake")
    me.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    me.uv_layers.new(name="UVMap").data.foreach_set("uv", [0, 0, 1, 0, 1, 1, 0, 1])
    me.materials.append(mat)
    obj = bpy.data.objects.new("lhr_bake", me)
    scene.collection.objects.link(obj)
    engine = scene.render.engine
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 4
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj],
                                   selected_editable_objects=[obj]):
        bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, margin=0, use_clear=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.filepath_raw = str(path)
    img.file_format = "PNG"
    img.save()
    scene.render.engine = engine
    bpy.data.objects.remove(obj)
    bpy.data.meshes.remove(me)
    bpy.data.materials.remove(mat)
    bpy.data.images.remove(img)
    log(f"baked {spec['from']} to {path}")


def target_materials(targets, textures):
    out = {}
    for name, t in sorted(targets.items()):
        if name in bpy.data.materials:
            bpy.data.materials[name].name = f"{name}.source"
        mat = bpy.data.materials.new(name)
        if mat.node_tree is None:
            mat.use_nodes = True
        bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        bsdf.inputs["Base Color"].default_value = t["base_color"]
        bsdf.inputs["Metallic"].default_value = t["metallic"]
        bsdf.inputs["Roughness"].default_value = t["roughness"]
        mat.diffuse_color = t["base_color"]
        # CAD skins are thin solids. Back faces drawn double-sided z-fight with the front faces 0.2 mm away.
        mat.use_backface_culling = True
        if name in textures:
            tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
            tex.image = bpy.data.images.load(str(textures[name]))
            mat.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        out[name] = mat
    return out


TWO_SIDED = "_2s"
AXIS_Z = 0.35
# Seam copies of a vertex are less than 1 um apart. The thinnest CAD skins are 0.2 mm thick.
WELD_M = 1e-5


def two_sided(mats, name):
    # An open surface has no back to hide, so it keeps a material that draws both sides.
    if name not in mats:
        mat = mats[name.removesuffix(TWO_SIDED)].copy()
        mat.name = name
        mat.use_backface_culling = False
        mats[name] = mat
    return name


def weld(me):
    # A CAD part comes as one patch per CAD face, with copies of the seam vertices. Decimated apart, the patches
    # pulled away from each other, and the seams opened into cracks that you could see through.
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(me)
    before = len(bm.verts)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=WELD_M)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    merged = before - len(bm.verts)
    # The islands that still have holes after the weld.
    bm.faces.index_update()
    open_faces = set()
    todo = [f for e in bm.edges if e.is_boundary for f in e.link_faces]
    while todo:
        f = todo.pop()
        if f.index not in open_faces:
            open_faces.add(f.index)
            todo.extend(g for e in f.edges for g in e.link_faces if g.index not in open_faces)
    bm.to_mesh(me)
    bm.free()
    return merged, np.array(sorted(open_faces), dtype=np.int64)


def two_side_faces(me, faces, mats):
    # Through the hole of an open island you see its back, so the island draws both sides. Closed islands keep
    # back-face culling, which keeps thin solids from z-fighting.
    if not len(faces):
        return
    idx = np.empty(len(me.polygons), dtype=np.int32)
    me.polygons.foreach_get("material_index", idx)
    names = [m.name for m in me.materials]
    lut = np.arange(len(names))
    for i, name in enumerate(list(names)):
        if not name.endswith(TWO_SIDED):
            twin = two_sided(mats, name + TWO_SIDED)
            if twin not in names:
                me.materials.append(mats[twin])
                names.append(twin)
            lut[i] = names.index(twin)
    idx[faces] = lut[idx[faces]]
    me.polygons.foreach_set("material_index", idx)


def orient_outward(me):
    me.calc_loop_triangles()
    if not len(me.loop_triangles):
        return None
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    tris = np.empty(len(me.loop_triangles) * 3, dtype=np.int32)
    me.loop_triangles.foreach_get("vertices", tris)
    volume, gap = geometry().orientation(co.reshape(-1, 3), tris.reshape(-1, 3))
    if gap > 0.01:
        # An open panel has no inside. Turn it to face away from the car, the side people look at.
        if not geometry().faces_away_from_axis(co.reshape(-1, 3), tris.reshape(-1, 3), AXIS_Z):
            me.flip_normals()
        return "open"
    if volume < 0:
        me.flip_normals()
        return "flipped"
    return None


def project_uvs(me, tile_m):
    n_loops = len(me.loops)
    if not n_loops:
        return
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    vidx = np.empty(n_loops, dtype=np.int32)
    me.loops.foreach_get("vertex_index", vidx)
    normals = np.empty(len(me.polygons) * 3)
    me.polygons.foreach_get("normal", normals)
    sizes = np.empty(len(me.polygons), dtype=np.int32)
    me.polygons.foreach_get("loop_total", sizes)
    per_loop = np.repeat(normals.reshape(-1, 3), sizes, axis=0)
    uv = geometry().box_uvs(co.reshape(-1, 3)[vidx], per_loop, tile_m)
    layer = me.uv_layers[0] if me.uv_layers else me.uv_layers.new(name="UVMap")
    layer.data.foreach_set("uv", uv.astype(np.float32).ravel())


def import_svn(path):
    coll = bpy.data.collections.new("svn")
    bpy.context.scene.collection.children.link(coll)
    bpy.context.view_layer.active_layer_collection = bpy.context.view_layer.layer_collection.children[coll.name]
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    new = [o for o in bpy.data.objects if o not in before]
    bpy.context.view_layer.active_layer_collection = bpy.context.view_layer.layer_collection
    log(f"added {len(new)} SVN parts from {path}: {sorted(o.name for o in new)}")


def disable_cutters(obj, excluded):
    off = []
    for mod in obj.modifiers:
        if mod.type == "BOOLEAN" and mod.object is not None and mod.object.name in excluded and \
                (mod.show_viewport or mod.show_render):
            mod.show_viewport = False
            mod.show_render = False
            off.append(mod.object.name)
    return off


SYMMETRY = {"body shell": "Nosecone", "front wing": r"\(Front Wing Assembly\)",
            "rear wing": r"\(Rear Wing Assembly With Airfoils\)", "side wings": r"\(Side Wing Assem\)"}


def symmetry(scene, dg, centre_y):
    import re
    out = {}
    for label, rx in SYMMETRY.items():
        lo, hi, n = np.full(3, np.inf), np.full(3, -np.inf), 0
        for o in scene.objects:
            if o.type == "MESH" and o.name not in ("Plane", "Plane.002") and \
                    any(re.search(rx, x) for x in [o.name, *parent_chain(o)]):
                a, b = world_bounds(o.evaluated_get(dg))
                lo, hi, n = np.minimum(lo, a), np.maximum(hi, b), n + 1
        out[label] = {"objects": n, "left_m": round(float(hi[1] - centre_y), 4),
                      "right_m": round(float(centre_y - lo[1]), 4)}
    return out


def eval_stats(obj, dg):
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    tris = mesh_triangles(me)
    sharp = me.attributes.get("sharp_edge")
    n_sharp = 0
    if sharp is not None and len(sharp.data):
        vals = np.empty(len(sharp.data), dtype=bool)
        sharp.data.foreach_get("value", vals)
        n_sharp = int(vals.sum())
    ev.to_mesh_clear()
    lo, hi = world_bounds(ev)
    return {"tris": tris, "sharp_edges": n_sharp, "min": [round(v, 4) for v in lo], "max": [round(v, 4) for v in hi]}


def cutaway(args):
    scene = bpy.context.scene
    unhide_all(scene, bpy.context.view_layer)
    scene.frame_set(args.frame)
    centre_y = args.centre_y
    dg = bpy.context.evaluated_depsgraph_get()
    booleans = []
    for o in sorted(scene.objects, key=lambda o: o.name):
        for m in o.modifiers:
            if m.type == "BOOLEAN":
                booleans.append({"object": o.name, "modifier": m.name, "operation": m.operation,
                                 "operand_type": m.operand_type, "operand": m.object.name if m.object else None,
                                 "collection": m.collection.name if m.collection else None,
                                 "solver": m.solver, "viewport": m.show_viewport, "render": m.show_render})
    before = symmetry(scene, dg, centre_y)
    cut = {o.name: eval_stats(o, dg) for o in scene.objects if any(
        m.type == "BOOLEAN" and m.object is not None and m.object.name == "Plane.002" for m in o.modifiers)}
    off = [o.name for o in scene.objects if disable_cutters(o, {"Plane.002"})]
    dg.update()
    after = symmetry(scene, dg, centre_y)
    for name in cut:
        cut[name] = {"with_cutaway": cut[name], "without": eval_stats(bpy.data.objects[name], dg)}
    nodes = []
    for o in sorted(scene.objects, key=lambda o: o.name):
        for m in o.modifiers:
            if m.type == "NODES":
                g = m.node_group
                on = eval_stats(o, dg)
                m.show_viewport = False
                dg.update()
                off_stats = eval_stats(o, dg)
                m.show_viewport = True
                dg.update()
                nodes.append({"object": o.name, "group": g.name if g else None,
                              "missing": bool(g is not None and getattr(g, "is_missing", False)),
                              "group_nodes": len(g.nodes) if g is not None else 0,
                              "with": on, "without": off_stats})
    report = {"centre_y": centre_y, "booleans": booleans, "disabled": off, "symmetry_with_cutaway": before,
              "symmetry_without": after, "cut_objects": cut, "geometry_nodes": nodes}
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "cutaway_report.json"
    path.write_text(json.dumps(report, indent=1), encoding="utf-8")
    log(f"wrote {path}: {len(booleans)} Boolean modifiers, {len(off)} use Plane.002 and are now off")
    for label in SYMMETRY:
        log(f"  {label}: left/right of centreline {before[label]['left_m']}/{before[label]['right_m']} m with "
            f"the cutaway, {after[label]['left_m']}/{after[label]['right_m']} m without")


def drop_unplanned(keep):
    doomed = [o for o in bpy.data.objects if o.type == "MESH" and o.name not in keep and not o.children]
    meshes = {o.data for o in doomed}
    bpy.data.batch_remove(doomed)
    bpy.data.batch_remove([m for m in meshes if m.users == 0])
    return len(doomed)


def baked_mesh(obj, dg, matrix):
    ev = obj.evaluated_get(dg)
    me = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=False, depsgraph=dg)
    fallback = len(me.polygons) == 0 and len(obj.data.polygons) > 0
    if fallback:
        bpy.data.meshes.remove(me)
        me = obj.data.copy()
    m = matrix @ ev.matrix_world
    me.transform(m)
    if m.to_3x3().determinant() < 0:
        me.flip_normals()
    return me, fallback


def assign_materials(me, targets, mats):
    unique = sorted(set(targets))
    me.materials.clear()
    for t in unique:
        me.materials.append(mats[t])
    lut = np.array([unique.index(t) for t in targets], dtype=np.int32)
    n = len(me.polygons)
    if n:
        idx = np.empty(n, dtype=np.int32)
        me.polygons.foreach_get("material_index", idx)
        me.polygons.foreach_set("material_index", lut[np.clip(idx, 0, len(lut) - 1)])


def tidy_layers(me):
    while len(me.uv_layers) > 1:
        me.uv_layers.remove(me.uv_layers[-1])
    if me.uv_layers:
        me.uv_layers[0].name = "UVMap"
    for name in [a.name for a in me.attributes if a.name == "custom_normal"]:
        me.attributes.remove(me.attributes[name])


def decimate_chunk(items, dg, work):
    temps = []
    for name, me, ratio in items:
        tmp = bpy.data.objects.new(f"tmp_{name}", me)
        work.objects.link(tmp)
        if ratio < 0.999 and mesh_triangles(me) > 64:
            mod = tmp.modifiers.new("decimate", "DECIMATE")
            mod.decimate_type = "COLLAPSE"
            mod.ratio = ratio
            mod.use_collapse_triangulate = True
        temps.append(tmp)
    dg.update()
    out = []
    for tmp in temps:
        full = tmp.data
        if tmp.modifiers:
            low = bpy.data.meshes.new_from_object(tmp.evaluated_get(dg), preserve_all_data_layers=False, depsgraph=dg)
        else:
            low = full.copy()
        bpy.data.objects.remove(tmp)
        bpy.data.meshes.remove(full)
        out.append(low)
    return out


class Shapes:
    # The boxes, sample points and BVH trees of decimated meshes, in the vehicle frame.
    def __init__(self, meshes):
        from mathutils import Vector
        from mathutils.bvhtree import BVHTree
        self.points, self.trees, boxes = [], [], []
        for me in meshes:
            co = np.empty(len(me.vertices) * 3)
            me.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3)
            self.trees.append(BVHTree.FromPolygons([Vector(v) for v in co], [tuple(f.vertices) for f in me.polygons]))
            self.points.append([Vector(v) for v in co[::max(1, len(co) // 1500)]])
            boxes.append([co.min(axis=0), co.max(axis=0)] if len(co) else [[np.inf] * 3, [-np.inf] * 3])
        self.boxes = np.array(boxes, dtype=float)

    def distance(self, a, b, limit, stop=0.0):
        # The gap between meshes a and b, or infinity when it is more than limit.
        best = math.inf
        for src, dst in ((a, b), (b, a)):
            tree = self.trees[dst]
            for v in self.points[src]:
                hit = tree.find_nearest(v, min(best, limit))
                if hit[0] is not None and hit[3] < best:
                    best = hit[3]
                    if best <= stop:
                        return best
        return best


# A part with "halves" in the plan is cut only if it reaches more than this far past the centre line on both sides.
CENTRE_M = 0.0005
# Each half reaches this far past the centre line, under the skin of the other half, so a gap in the seam shows skin.
TONGUE_M = 0.004
# The end of the tongue sinks this far under the skin. In game the halves sat up to 0.6 mm apart.
TONGUE_SINK_M = 0.0008


def flip_to_match(new, edge):
    start = {f in new: next(c.vert for c in f.loops if c.edge == edge) for f in edge.link_faces}
    if start[True] == start[False]:
        for f in new:
            f.normal_flip()


def edge_loops(edges):
    left, out = set(edges), []
    while left:
        loop, todo = [], [left.pop()]
        while todo:
            e = todo.pop()
            loop.append(e)
            for o in {o for v in e.verts for o in v.link_edges if o in left}:
                left.discard(o)
                todo.append(o)
        out.append(loop)
    return out


def ring(loop):
    nxt = {}
    for e in loop:
        a, b = e.verts
        nxt.setdefault(a, []).append(b)
        nxt.setdefault(b, []).append(a)
    first = loop[0].verts[0]
    out, prev, v = [first], None, first
    while True:
        step = next((w for w in nxt[v] if w is not prev), None)
        if step is None or step is first:
            break
        out.append(step)
        prev, v = v, step
    return np.array([(w.co.x, w.co.z) for w in out])


def inside(point, poly):
    x, z = point
    a, b = poly, np.roll(poly, -1, axis=0)
    cross = (a[:, 1] > z) != (b[:, 1] > z)
    xs = a[cross, 0] + (z - a[cross, 1]) * (b[cross, 0] - a[cross, 0]) / (b[cross, 1] - a[cross, 1])
    return int(np.count_nonzero(xs > x)) % 2 == 1


def cap_cut(bm, cut):
    # Each loop gets its own cap. The cap of the outer skin covers the whole section, so a broken end shows carbon.
    import bmesh
    mats = [e.link_faces[0].material_index for e in cut]
    mat = max(sorted(set(mats)), key=mats.count)
    for loop in edge_loops(cut):
        made = bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=loop, normal=(0, 1, 0))
        cap = {f for f in made["geom"] if isinstance(f, bmesh.types.BMFace)}
        for f in cap:
            f.material_index = mat
        if cap:
            flip_to_match(cap, next(e for e in loop if len(e.link_faces) == 2))


def sink_tongue(bm, outward):
    # Shrink toward the mid line and mid chord, so the skins keep their order and the tongue end stays under the skin.
    rings = [ring(loop) for loop in edge_loops([e for e in bm.edges if all(abs(v.co.y) < 1e-6 for v in e.verts)])]
    outer = [r for i, r in enumerate(rings) if not any(inside(r[0], o) for j, o in enumerate(rings) if j != i)]
    if not outer:
        return
    for v in bm.verts:
        t = min(outward * v.co.y / TONGUE_M, 1.0)
        if t <= 1e-6:
            continue
        x, z = v.co.x, v.co.z
        r = next((r for r in outer if inside((x, z), r)), None)
        if r is None:
            r = min(outer, key=lambda r: float(np.min(np.hypot(r[:, 0] - x, r[:, 1] - z))))
        lo, hi = r[:, 0].min(), r[:, 0].max()
        v.co.x = (lo + hi) / 2 + (1 - t * min(2 * TONGUE_SINK_M / max(hi - lo, 1e-9), 0.4)) * (x - (lo + hi) / 2)
        a, b = r, np.roll(r, -1, axis=0)
        cross = (a[:, 0] > x) != (b[:, 0] > x)
        if cross.sum() >= 2:
            zs = a[cross, 1] + (x - a[cross, 0]) * (b[cross, 1] - a[cross, 1]) / (b[cross, 0] - a[cross, 0])
            mid, half = (zs.max() + zs.min()) / 2, (zs.max() - zs.min()) / 2
            v.co.z = mid + (1 - t * min(TONGUE_SINK_M / max(half, 1e-9), 0.4)) * (z - mid)


def sharp_seam(me):
    # The tongue sinks away from the seam. A sharp seam keeps the tongue out of the shading of the skin next to it.
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    ends = np.empty(len(me.edges) * 2, dtype=np.int64)
    me.edges.foreach_get("vertices", ends)
    on = np.all(np.abs(co[1::3][ends.reshape(-1, 2)]) < 1e-6, axis=1)
    sharp = me.attributes.get("sharp_edge") or me.attributes.new("sharp_edge", "BOOLEAN", "EDGE")
    value = np.zeros(len(me.edges), dtype=bool)
    sharp.data.foreach_get("value", value)
    sharp.data.foreach_set("value", value | on)
    return int(on.sum())


def split_halves(lows, objects):
    # Cut after decimation, at y = 0 for the seam and past it for the tongue, so both halves share the seam vertices.
    import bmesh
    out = {}
    for name in sorted(lows):
        halves = objects[name].get("halves")
        me = lows[name]
        if not halves or not len(me.vertices):
            continue
        co = np.empty(len(me.vertices) * 3)
        me.vertices.foreach_get("co", co)
        if co[1::3].min() > -CENTRE_M or co[1::3].max() < CENTRE_M:
            continue
        for side in ("left", "right"):
            half = me.copy()
            bm = bmesh.new()
            bm.from_mesh(half)
            outward = -1.0 if side == "left" else 1.0
            bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], dist=1e-7, plane_co=(0, 0, 0),
                                   plane_no=(0, 1, 0))
            bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], dist=1e-7,
                                   plane_co=(0, outward * TONGUE_M, 0), plane_no=(0, 1, 0),
                                   clear_inner=side == "left", clear_outer=side == "right")
            cut = [e for e in bm.edges if e.is_boundary and all(abs(v.co.y - outward * TONGUE_M) < 1e-6 for v in e.verts)]
            if cut:
                sink_tongue(bm, outward)
                cap_cut(bm, cut)
            bm.to_mesh(half)
            bm.free()
            lows[f"{name} [{side}]"] = half
            out[f"{name} [{side}]"] = {"group": halves[side], "source": name}
        bpy.data.meshes.remove(lows.pop(name))
    log(f"cut {len(out) // 2} parts at the centre line: {sorted({h['source'] for h in out.values()})}")
    return out


def settle_attached(lows, group_of):
    # A fastener that a rule keeps in group @attached joins the group of the part it touches. A part that moves wins
    # over the body, so a rod end goes with its arm. A fastener that touches no kept part is dropped.
    g = geometry()
    names = sorted(lows)
    loose = [n for n in names if group_of[n] == g.ATTACHED]
    if not loose:
        return {"kept": 0, "dropped": 0}
    shapes = Shapes([lows[n] for n in names])
    fixed = np.array([group_of[n] != g.ATTACHED for n in names])
    found = g.attach(shapes.boxes, fixed, shapes.distance, g.TOUCH_M, rank=lambda j: group_of[names[j]] == "body")
    for i in sorted(found):
        group_of[names[i]] = group_of[names[found[i]]]
    dropped = [n for n in loose if group_of[n] == g.ATTACHED]
    for n in dropped:
        bpy.data.meshes.remove(lows.pop(n))
    log(f"attached {len(loose) - len(dropped)} fasteners to the parts they touch. Dropped {len(dropped)} that touch "
        f"no kept part")
    by_group = {}
    for n in loose:
        if n not in dropped:
            by_group[group_of[n]] = by_group.get(group_of[n], 0) + 1
    return {"kept": len(loose) - len(dropped), "dropped": len(dropped), "groups": dict(sorted(by_group.items()))}


def ancestors(name, source=None):
    out, obj = [name], bpy.data.objects.get((source or {}).get(name, name))
    while obj is not None and obj.parent is not None:
        obj = obj.parent
        out.append(obj.name)
    return out


def floating_groups(lows, group_of, source=None):
    # Kept parts that touch nothing that leads to the rest of the car: a gap where a dropped part, such as a rod end,
    # held them. check_floating in __main__.py fails the build on a group that part_rules.json does not allow.
    g = geometry()
    names = sorted(lows)
    shapes = Shapes([lows[n] for n in names])
    found = g.clusters(shapes.boxes, lambda a, b: shapes.distance(a, b, g.TOUCH_M, g.TOUCH_M) <= g.TOUCH_M, g.TOUCH_M)
    out = []
    for members in found[1:]:
        inside = np.zeros(len(names), dtype=bool)
        inside[members] = True
        gap, nearest = g.FAR_M, None
        for a in members:
            for b in g.near_boxes(shapes.boxes, a, g.FAR_M, ~inside):
                d = shapes.distance(a, int(b), gap)
                if d < gap:
                    gap, nearest = d, names[int(b)]
        box = shapes.boxes[members]
        out.append({"objects": len(members), "triangles": sum(mesh_triangles(lows[names[a]]) for a in members),
                    "gap_m": round(gap, 4) if nearest else None, "nearest": nearest,
                    "groups": sorted({group_of[names[a]] for a in members}),
                    "box_m": [box[:, 0].min(axis=0).round(3).tolist(), box[:, 1].max(axis=0).round(3).tolist()],
                    "names": [names[a] for a in members][:8],
                    "ancestors": sorted({x for a in members for x in ancestors(names[a], source)})})
    log(f"{len(found)} groups of touching parts. {len(out)} stand apart from the largest")
    return out


def join_group(name, meshes, work):
    objs = []
    for i, me in enumerate(meshes):
        o = bpy.data.objects.new(f"{name}.{i:05d}", me)
        work.objects.link(o)
        objs.append(o)
    root = objs[0]
    if len(objs) > 1:
        with bpy.context.temp_override(active_object=root, object=root, selected_objects=objs,
                                       selected_editable_objects=objs):
            bpy.ops.object.join()
    root.name = name
    root.data.name = name
    root.data.shade_smooth()
    root.data.set_sharp_from_angle(angle=np.radians(35.0))
    return root


def export_glb(obj, path):
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True, export_yup=False,
                              export_apply=False, export_animations=False, export_materials="EXPORT")


def build(args):
    from mathutils import Matrix
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    unhide_all(scene, view_layer)
    excluded = set(plan["excluded"])
    cut = {}
    for name in plan["objects"]:
        off = disable_cutters(bpy.data.objects[name], excluded)
        if off:
            cut[name] = off
    log(f"disabled Boolean modifiers that use excluded cutters on {len(cut)} objects: {sorted(cut)}")
    log(f"removed {drop_unplanned(set(plan['objects']))} dropped or excluded mesh objects from memory")
    scene.frame_set(plan["frame"])
    dg = bpy.context.evaluated_depsgraph_get()
    t = plan["transform"]
    matrix = Matrix([list(r) + [v] for r, v in zip(t["rotation"], t["translation"], strict=True)] + [[0, 0, 0, 1]])
    textures = {}
    for name, spec in plan["targets"].items():
        if spec.get("bake"):
            textures[name] = args.out / "textures" / f"{name}.png"
            bake_texture(spec["bake"], textures[name])
    mats = target_materials(plan["targets"], textures)
    tile_m = next((t["bake"]["tile_m"] for t in plan["targets"].values() if t.get("bake")), 1.0)
    work = bpy.data.collections.new("lhr_build")
    scene.collection.children.link(work)
    lows = {}
    names = sorted(plan["objects"])
    fallbacks, oriented, welded, open_islands = [], {"flipped": [], "open": []}, 0, 0
    for start in range(0, len(names), 250):
        items = []
        for name in names[start:start + 250]:
            obj = bpy.data.objects[name]
            me, fallback = baked_mesh(obj, dg, matrix)
            if fallback:
                fallbacks.append(name)
            merged, open_faces = weld(me)
            welded += merged
            state = orient_outward(me)
            targets = plan["objects"][name]["targets"]
            if state:
                oriented[state].append(name)
            if state == "open":
                targets = [two_sided(mats, t + TWO_SIDED) for t in targets]
            assign_materials(me, targets, mats)
            if state != "open":
                two_side_faces(me, open_faces, mats)
                open_islands += len(open_faces)
            tidy_layers(me)
            items.append((name, me, plan["objects"][name]["ratio"]))
        for (name, _, _), low in zip(items, decimate_chunk(items, dg, work), strict=True):
            lows[name] = low
        log(f"baked and decimated {min(start + 250, len(names))}/{len(names)} objects")
    if fallbacks:
        log(f"modifiers gave empty meshes, so the base mesh is used for: {fallbacks}")
    log(f"welded {welded} seam vertices. Turned {len(oriented['flipped'])} inside-out objects outward. "
        f"{len(oriented['open'])} objects are open surfaces, "
        f"{sum(plan['objects'][n]['tris'] for n in oriented['open'])} triangles. {open_islands} faces of other "
        f"objects are on open islands and draw both sides")
    halves = split_halves(lows, plan["objects"])
    group_of = {n: halves[n]["group"] if n in halves else plan["objects"][n]["group"] for n in lows}
    attached = settle_attached(lows, group_of)
    groups = {}
    for name in sorted(lows):
        groups.setdefault(group_of[name], []).append(lows[name])
    floating = floating_groups(lows, group_of, {n: h["source"] for n, h in halves.items()})
    parts = args.out / "parts"
    parts.mkdir(parents=True, exist_ok=True)
    rows = {}
    seams = {h["group"] for h in halves.values()}
    for group in sorted(groups):
        obj = join_group(plan["meshes"][group], groups[group], work)
        if group in seams:
            log(f"{group}: {sharp_seam(obj.data)} sharp seam edges")
        project_uvs(obj.data, tile_m)
        path = parts / f"{group}.glb"
        export_glb(obj, path)
        before = sum(o["tris"] for o in plan["objects"].values() if o["group"] == group)
        rows[group] = {"before": before, "after": mesh_triangles(obj.data),
                       "materials": [m.name for m in obj.data.materials], "file": str(path)}
        log(f"exported {path}: {rows[group]['after']} triangles")
    total_before = sum(r["before"] for r in rows.values())
    total_after = sum(r["after"] for r in rows.values())
    print(f"\n{'group':18} {'before':>10} {'after':>10}")
    for g, r in rows.items():
        print(f"{g:18} {r['before']:10} {r['after']:10}")
    print(f"{'total':18} {total_before:10} {total_after:10}")
    report = {"groups": rows, "before": total_before, "after": total_after, "boolean_cutters_disabled": cut,
              "base_mesh_fallbacks": fallbacks, "orientation": oriented, "welded_vertices": welded,
              "open_island_faces": open_islands, "attached": attached, "floating": floating,
              "cut_at_centre_line": sorted({h["source"] for h in halves.values()}),
              "textures": {k: str(v) for k, v in textures.items()}}
    (args.out / "build_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


def import_scene(paths, zup=False):
    from mathutils import Matrix
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for path in paths:
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=str(path))
        for obj in set(bpy.data.objects) - before:
            # closeup mode hides the GLBs of a part by this name, and finds the UV1 of their faces by it.
            obj["lhr_source"] = Path(path).stem
        if zup:
            # The importer turns glTF's Y-up into Z-up. The build writes Z-up files, so turn them back.
            for obj in set(bpy.data.objects) - before:
                if obj.parent is None:
                    obj.matrix_world = Matrix.Rotation(-math.pi / 2, 4, "X") @ obj.matrix_world
    log(f"imported {len(paths)} files: {len(bpy.data.objects)} objects, {len(bpy.data.materials)} materials")


def main():
    args = blender_args()
    if args.import_path:
        import_scene(args.import_path, args.zup)
    if args.svn:
        import_svn(args.svn)
    for mode in args.modes:
        {"inventory": inventory, "cutaway": cutaway, "render": render, "build": build, "closeup": closeup}[mode](args)


if __name__ == "__main__":
    main()
