import copy
import itertools
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from beamng.mesh.blend.geometry import ATTACHED

CORNERS = ("fl", "fr", "rl", "rr")
MATCH_KEYS = ("name", "chain", "inside", "material", "collection")
DROP = "drop"
SVN_PREFIX = "computa"


class RulesError(ValueError):
    pass


@dataclass
class Rule:
    id: str
    group: str
    reason: str
    detail: float = 1.0
    anchor: bool = False
    patterns: dict = field(default_factory=dict)
    decimate: bool = True
    halves: bool = False

    def matches(self, obj):
        return all(any(rx.search(v) for v in object_fields(obj, key)) for key, rx in self.patterns.items())


@dataclass
class Rules:
    rules: list
    unmatched: Rule
    aliases: dict
    exclude_names: set
    exclude_types: set
    materials: dict
    frame: dict
    groups: set
    hints: list = field(default_factory=list)
    imports: dict = field(default_factory=dict)
    replaces: list = field(default_factory=list)
    by_part: list = field(default_factory=list)
    by_object: list = field(default_factory=list)
    cad: dict = field(default_factory=dict)
    floating: list = field(default_factory=list)

    def group_for(self, template, corner):
        if "{corner}" not in template:
            return template
        g = template.format(corner=corner)
        return self.aliases.get(g, g)


@dataclass
class FrameFit:
    rotation: np.ndarray
    translation: np.ndarray
    residuals: dict
    rms: float
    candidates: int
    hints: dict

    def apply(self, p):
        return np.asarray(p, dtype=float) @ self.rotation.T + self.translation


def object_fields(obj, key):
    if key == "name":
        return [obj["name"]]
    if key == "chain":
        return [obj["name"], *obj.get("parents", [])]
    if key == "inside":
        return list(obj.get("parents", []))
    if key == "material":
        return [m for m in obj.get("materials", []) if m]
    return list(obj.get("collections", []))


def template_groups(template):
    return {Path(m["source"]).stem for m in template["meshes"]}


def merged_template(main, *others):
    # Rules may name the groups of any template. Each template still writes its own spec and DAE.
    return {**main, "meshes": [m for t in (main, *others) for m in t["meshes"]]}


def compile_rule(raw, groups, aliases, index):
    rid = raw.get("id") or f"#{index}"
    for key in ("id", "group", "reason"):
        if not raw.get(key):
            raise RulesError(f"rule {rid}: '{key}' is missing")
    match = raw.get("match", {})
    if not match and rid != "unmatched":
        raise RulesError(f"rule {rid}: 'match' is empty")
    bad = set(match) - set(MATCH_KEYS)
    if bad:
        raise RulesError(f"rule {rid}: unknown match keys {sorted(bad)}")
    patterns = {}
    for key, rx in match.items():
        try:
            patterns[key] = re.compile(rx)
        except re.error as e:
            raise RulesError(f"rule {rid}: bad regex for '{key}': {e}") from e
    for key, default in (("decimate", True), ("halves", False)):
        if raw.get(key, default) not in (True, False):
            raise RulesError(f"rule {rid}: {key} must be true or false")
    if raw.get("halves") and "{corner}" not in raw["group"]:
        raise RulesError(f"rule {rid}: halves needs a group with {{corner}}")
    rule = Rule(rid, raw["group"], raw["reason"], float(raw.get("detail", 1.0)), bool(raw.get("anchor")), patterns,
                raw.get("decimate", True), raw.get("halves", False))
    if rule.detail <= 0:
        raise RulesError(f"rule {rid}: detail must be above 0")
    if rule.group not in (DROP, ATTACHED):
        for g in expand_group(rule.group, aliases):
            if g not in groups:
                raise RulesError(f"rule {rid}: group '{g}' is not in the mesh template")
    return rule


def expand_group(template, aliases):
    if "{corner}" not in template:
        return [aliases.get(template, template)]
    return [aliases.get(template.format(corner=c), template.format(corner=c)) for c in CORNERS]


def expand_variants(data, choices=None):
    # Each variant, for example the dash, has candidates by part number. The chosen one becomes rules, an svn import
    # or a cad source, which `python -m beamng.mesh.cad` makes after the Blender build.
    data = copy.deepcopy(data)
    rules = data.setdefault("rules", [])
    imports = data.setdefault("svn", {}).setdefault("imports", [])
    for name, v in data.get("variants", {}).items():
        cands = v["candidates"]
        use = (choices or {}).get(name) or v["use"]
        if use not in cands:
            raise RulesError(f"variant {name}: no candidate {use!r}. The candidates are {sorted(cands)}")
        c = cands[use]
        if sum(bool(c.get(k)) for k in ("scene", "svn", "cad")) != 1:
            raise RulesError(f"variant {name} candidate {use}: give one of 'scene', 'svn' and 'cad'")
        scene = [x["scene"] for x in cands.values() if x.get("scene")]
        others = [x["scene"] for k, x in cands.items() if k != use and x.get("scene")]
        reason = f"{name} {use}: {c['reason']}"
        head = []
        if others:
            head.append({"id": f"{name}_unused", "match": {"chain": "|".join(f"(?:{x})" for x in others)},
                         "group": DROP, "reason": f"The {name} candidates other than {use}."})
        if c.get("screen"):
            if not c.get("scene"):
                raise RulesError(f"variant {name} candidate {use}: 'screen' works only with a 'scene' candidate")
            head.append({"id": f"{name}_screen", "match": {"chain": c["scene"], "name": c["screen"]},
                         "group": v["screen_group"], "reason": f"The display face of {name} {use}."})
        if c.get("scene"):
            at = next((i for i, r in enumerate(rules) if r.get("id") == v["before"]), None)
            if at is None:
                raise RulesError(f"variant {name}: 'before' names no rule: {v['before']!r}")
            rules.insert(at, {"id": name, "match": {"chain": c["scene"]}, "group": v["group"],
                              "detail": v.get("detail", 1.0), "reason": reason})
        elif c.get("cad"):
            # A cad source may write more groups than the dash and its screen, such as a part that moves.
            data.setdefault("cad", {})[name] = {"source": c["cad"],
                                                "groups": [v["group"], v["screen_group"], *c.get("groups", [])],
                                                "reason": reason}
        else:
            imp = {"id": name, "node": c["svn"], "group": v["group"], "material": c.get("material", "black"),
                   "detail": v.get("detail", 1.0), "reason": reason}
            if scene:
                imp["replaces"] = "|".join(f"(?:{x})" for x in scene)
            imports.append(imp)
        rules[0:0] = head
    return data


def load_rules(path, template, choices=None):
    data = expand_variants(json.loads(Path(path).read_text(encoding="utf-8")), choices)
    groups = template_groups(template)
    aliases = data.get("aliases", {})
    ids = [r.get("id") for r in data.get("rules", [])]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise RulesError(f"duplicate rule ids: {dupes}")
    rules = [compile_rule(r, groups, aliases, i) for i, r in enumerate(data.get("rules", []))]
    unmatched = compile_rule({**data["unmatched"], "id": "unmatched"}, groups, aliases, -1)
    if not any(r.anchor for r in rules):
        raise RulesError("no rule has 'anchor': true, so the wheel centres cannot be found")
    excl = data.get("exclude", {})
    frame = data.get("frame", {})
    hints = []
    for h in frame.get("hints", []):
        if h.get("expect") not in HINT_TESTS:
            raise RulesError(f"frame hint {h.get('id')}: expect must be one of {sorted(HINT_TESTS)}")
        hints.append((compile_rule({**h, "group": DROP}, groups, aliases, -1), h["expect"]))
    materials = data.get("materials", {})
    imports, replaces = compile_imports(data.get("svn", {}).get("imports", []), groups, aliases, materials)
    cad = data.get("cad", {})
    for name, c in cad.items():
        unknown = sorted(set(c["groups"]) - groups)
        if unknown:
            raise RulesError(f"variant {name}: the cad groups {unknown} are not in the template")
    return Rules(rules, unmatched, aliases, set(excl.get("names", [])), set(excl.get("types", [])),
                 materials, frame, groups, hints, imports, replaces, compile_by_part(materials, groups, aliases),
                 compile_by_object(materials, groups, aliases), cad, compile_floating(data.get("floating", [])))


def compile_floating(raw):
    # Groups of parts that may stand apart from the car, each with the reason. check_floating allows a group when
    # one of its objects or their ancestors matches.
    out = []
    for i, f in enumerate(raw):
        fid = f.get("id") or f"#{i}"
        for key in ("id", "match", "reason"):
            if not f.get(key):
                raise RulesError(f"floating {fid}: '{key}' is missing")
        try:
            out.append((fid, re.compile(f["match"]), f["reason"]))
        except re.error as e:
            raise RulesError(f"floating {fid}: bad regex: {e}") from e
    return out


def compile_imports(raw, groups, aliases, materials):
    imports, replaces = {}, []
    targets = set(materials.get("targets", {}))
    for i, imp in enumerate(raw):
        rid = imp.get("id") or f"#{i}"
        for key in ("id", "node", "group", "reason"):
            if not imp.get(key):
                raise RulesError(f"svn import {rid}: '{key}' is missing")
        if rid in imports:
            raise RulesError(f"svn import {rid}: the id is used twice")
        rule = compile_rule({"id": f"svn:{rid}", "match": {"name": imp["node"]}, "group": imp["group"],
                             "reason": imp["reason"], "detail": imp.get("detail", 1.0)}, groups, aliases, i)
        material = imp.get("material")
        if imp["group"] != DROP and material != "inherit" and material not in targets:
            raise RulesError(f"svn import {rid}: material must be 'inherit' or a target, not {material!r}")
        if material == "inherit" and not imp.get("replaces"):
            raise RulesError(f"svn import {rid}: 'inherit' needs 'replaces'")
        imports[rid] = {**imp, "rule": rule}
        if imp.get("replaces"):
            replaces.append((rid, compile_rule({"id": f"svn:{rid}", "match": {"chain": imp["replaces"]},
                                                "group": DROP, "reason": imp["reason"]}, groups, aliases, i)))
    return imports, replaces


def compile_by_part(materials, groups, aliases):
    out = []
    targets = set(materials.get("targets", {}))
    for i, raw in enumerate(materials.get("by_part", [])):
        rule = compile_rule({**raw, "group": DROP}, groups, aliases, i)
        if raw.get("leftover") not in targets:
            raise RulesError(f"material rule {rule.id}: leftover target {raw.get('leftover')!r} is not a target")
        out.append((rule, raw["leftover"]))
    return out


def compile_by_object(materials, groups, aliases):
    # A whole object takes one target, whatever its materials, for example a panel lamp that shares Yellow Plastic.
    out = []
    targets = set(materials.get("targets", {}))
    for i, raw in enumerate(materials.get("by_object", [])):
        rule = compile_rule({**raw, "group": DROP}, groups, aliases, i)
        if raw.get("target") not in targets:
            raise RulesError(f"material rule {rule.id}: target {raw.get('target')!r} is not a target")
        out.append((rule, raw["target"]))
    return out


def svn_import(name):
    parts = name.split(":")
    return parts[1] if len(parts) >= 3 and parts[0] == SVN_PREFIX else None


def assign(obj, rules):
    imp = svn_import(obj["name"])
    if imp is not None:
        if imp not in rules.imports:
            raise RulesError(f"object {obj['name']} comes from an svn import that the rules do not name")
        return rules.imports[imp]["rule"]
    for _, rule in rules.replaces:
        if rule.matches(obj):
            return rule
    return classify(obj, rules)


def object_targets(obj, inventory_materials, rules):
    whole = next((t for rule, t in rules.by_object if rule.matches(obj)), None)
    if whole is not None:
        return [(whole, "object")] * len(obj.get("materials") or [""])
    part = next((t for rule, t in rules.by_part if rule.matches(obj)), None)
    out = []
    for m in obj.get("materials") or [""]:
        target, why = map_material(m or "", inventory_materials.get(m or ""), rules.materials)
        if why.startswith("leftover") and part is not None:
            target, why = part, "part"
        out.append((target, why))
    return out


def classify(obj, rules):
    for rule in rules.rules:
        if rule.matches(obj):
            return rule
    return rules.unmatched


def centre(obj):
    return (np.asarray(obj["min"], dtype=float) + np.asarray(obj["max"], dtype=float)) / 2


def cluster_wheels(objs, radius=0.3):
    clusters = []
    for o in sorted(objs, key=lambda o: o["name"]):
        c = centre(o)
        for cl in clusters:
            if np.linalg.norm(cl["centre"] - c) < radius:
                cl["lo"] = np.minimum(cl["lo"], o["min"])
                cl["hi"] = np.maximum(cl["hi"], o["max"])
                cl["centre"] = (cl["lo"] + cl["hi"]) / 2
                cl["names"].append(o["name"])
                break
        else:
            lo, hi = np.asarray(o["min"], float), np.asarray(o["max"], float)
            clusters.append({"lo": lo, "hi": hi, "centre": (lo + hi) / 2, "names": [o["name"]]})
    return clusters


def axis_rotations(proper=True):
    out = []
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product((1.0, -1.0), repeat=3):
            m = np.zeros((3, 3))
            for row, (col, s) in enumerate(zip(perm, signs, strict=True)):
                m[row, col] = s
            if (round(np.linalg.det(m)) == 1) == proper:
                out.append(m)
    return out


HINT_TESTS = {
    "front": lambda p, mid: p[0] > mid[0],
    "rear": lambda p, mid: p[0] < mid[0],
    "left": lambda p, mid: p[1] > mid[1],
    "right": lambda p, mid: p[1] < mid[1],
    "up": lambda p, mid: p[2] > mid[2],
}


def solve_frame(points, targets, hints=None, tol=0.005):
    names = list(targets)
    pts = np.asarray(points, dtype=float)
    tgt = np.array([targets[n] for n in names], dtype=float)
    if pts.shape != tgt.shape:
        raise RulesError(f"found {len(pts)} wheel centres in the scene, expected {len(names)}")
    cands = []
    for proper in (True, False):
        for rot in axis_rotations(proper):
            rotated = pts @ rot.T
            for perm in itertools.permutations(range(len(names))):
                p = rotated[list(perm)]
                t = (tgt - p).mean(axis=0)
                res = np.linalg.norm(p + t - tgt, axis=1)
                cands.append((float(np.sqrt((res ** 2).mean())), proper, rot, t, res))
    best = min(c[0] for c in cands)
    near = [c for c in cands if c[0] <= best + tol]
    mid = tgt.mean(axis=0)
    hints = hints or {}

    def checks(c):
        return {k: bool(HINT_TESTS[expect](np.asarray(p) @ c[2].T + c[3], mid)) for k, (p, expect) in hints.items()}

    rms, proper, rot, t, res = max(near, key=lambda c: (sum(checks(c).values()), c[1], -c[0]))
    fit = FrameFit(rot, t, dict(zip(names, res.tolist(), strict=True)), rms, len(near),
                   checks((rms, proper, rot, t, res)))
    if not proper:
        raise RulesError("the best fit of the wheel centres and hints is a mirror image")
    failed = sorted(k for k, ok in fit.hints.items() if not ok)
    if failed:
        raise RulesError(f"no axis-aligned rotation meets the frame hints {failed}")
    return fit


def vehicle_wheel_centres(vehicle_yml):
    import yaml
    data = yaml.safe_load(Path(vehicle_yml).read_text(encoding="utf-8"))
    out = {}
    for corner in CORNERS:
        x, y, z = (float(v) for v in data["front" if corner[0] == "f" else "rear"]["suspension"]["wheel_center_m"])
        out[corner] = np.array([x, y if corner[1] == "l" else -y, z])
    return out


def nearest_corner(p, wheel_centres):
    return min(wheel_centres, key=lambda c: float(np.linalg.norm(np.asarray(p) - wheel_centres[c])))


def allocate(tris, weights, budget):
    tris = np.asarray(tris, dtype=float)
    weights = np.asarray(weights, dtype=float)
    if tris.sum() <= budget:
        return np.ones_like(tris)
    lo, hi = 0.0, 1.0 / weights.min()
    for _ in range(100):
        k = (lo + hi) / 2
        if (tris * np.minimum(1.0, k * weights)).sum() > budget:
            hi = k
        else:
            lo = k
    return np.minimum(1.0, lo * weights)


def srgb(linear):
    c = np.clip(np.asarray(linear[:3], dtype=float), 0.0, 1.0)
    return np.where(c <= 0.0031308, 12.92 * c, 1.055 * c ** (1 / 2.4) - 0.055)


def map_material(name, info, materials):
    for r in materials["rules"]:
        if re.search(r["match"], name or ""):
            return r["target"], r["id"]
    left = materials["leftovers"]
    base = None
    if info:
        bc = (info.get("principled") or {}).get("Base Color")
        base = bc if isinstance(bc, list) else info.get("viewport")
    if base is None:
        return left["light"], "leftover-none"
    c = srgb(base)
    top = float(c.max())
    if top <= 0 or (top - float(c.min())) / top < left["neutral_saturation"]:
        return (left["dark"], "leftover-dark") if top < left["dark_below"] else (left["light"], "leftover-light")
    targets = materials["targets"]
    h = hue(c)
    best = min(left["accents"], key=lambda t: abs((hue(targets[t]["match_srgb"]) - h + 180.0) % 360.0 - 180.0))
    return best, "leftover-accent"


def hue(rgb):
    import colorsys
    return colorsys.rgb_to_hsv(*(float(v) for v in rgb[:3]))[0] * 360.0


def plan(inventory, rules, wheel_centres, budget):
    excluded, kept = [], []
    for o in inventory["objects"]:
        if o["type"] != "MESH" or o["name"] in rules.exclude_names:
            excluded.append(o["name"])
        else:
            kept.append(o)
    assigned = sorted(((o, assign(o, rules)) for o in kept), key=lambda a: svn_import(a[0]["name"]) is not None)
    clusters = cluster_wheels([o for o, r in assigned if r.anchor])
    hints = {}
    for rule, expect in rules.hints:
        found = [centre(o) for o in kept if rule.matches(o)]
        if not found:
            raise RulesError(f"frame hint {rule.id} matches no object")
        hints[rule.id] = (np.mean(found, axis=0), expect)
    fit = solve_frame([c["centre"] for c in clusters], wheel_centres, hints)
    objects, dropped, unmatched, inherited, undecimated = {}, {}, [], {}, set()
    mats = inventory["materials"]
    for o, r in assigned:
        if r.group == DROP:
            d = dropped.setdefault(r.id, {"objects": 0, "tris": 0})
            d["objects"] += 1
            d["tris"] += o["tris"]
            if r.id.startswith("svn:"):
                slots = object_targets(o, mats, rules)
                for target, _ in slots:
                    votes = inherited.setdefault(r.id[4:], {})
                    votes[target] = votes.get(target, 0) + o["tris"] / len(slots)
            continue
        corner = nearest_corner(fit.apply(centre(o)), wheel_centres) if "{corner}" in r.group else None
        imp = svn_import(o["name"])
        if imp is None:
            slots = object_targets(o, mats, rules)
        else:
            forced = rules.imports[imp]["material"]
            if forced == "inherit":
                if imp not in inherited:
                    raise RulesError(f"svn import {imp}: 'replaces' matched no object, so nothing to inherit")
                forced = max(sorted(inherited[imp]), key=lambda t: inherited[imp][t])
            slots = [(forced, "svn")] * len(o.get("materials") or [""])
        if not r.decimate:
            undecimated.add(o["name"])
        objects[o["name"]] = {"group": rules.group_for(r.group, corner), "rule": r.id, "tris": o["tris"],
                              "detail": r.detail, "by_geometry": corner is not None,
                              "materials": o.get("materials", []), "targets": [t for t, _ in slots],
                              "why": [w for _, w in slots]}
        if r.halves:
            # extract.py build cuts the part at y = 0 if it crosses the centre line. Each half goes to this group.
            objects[o["name"]]["halves"] = {side: rules.group_for(r.group, corner[0] + side[0])
                                            for side in ("left", "right")}
        if r is rules.unmatched:
            unmatched.append([o["name"], o["tris"]])
    targets = rules.materials["targets"]
    # Decimation folds thin skins over, and the folds show as holes or dark specks. On coarse curved parts, such as
    # the frame tubes, it makes facets.
    whole = {n for n, o in objects.items() if any(targets.get(t, {}).get("decimate") is False for t in o["targets"])}
    whole |= undecimated
    names = sorted(set(objects) - whole)
    ratios = allocate([objects[n]["tris"] for n in names], [objects[n]["detail"] for n in names],
                      max(0, budget - sum(objects[n]["tris"] for n in whole)))
    for n, ratio in zip(names, ratios, strict=True):
        objects[n]["ratio"] = round(float(ratio), 5)
    for n in whole:
        objects[n]["ratio"] = 1.0
    summary = {}
    for o in objects.values():
        for target, why in zip(o["targets"], o["why"], strict=True):
            if target not in targets:
                raise RulesError(f"object {o['rule']} maps to unknown material target '{target}'")
            row = summary.setdefault(target, {})
            row[why] = row.get(why, 0) + o["tris"] / len(o["targets"])
    return {
        "source": inventory.get("source"),
        "frame": inventory.get("frame", 0),
        "budget": budget,
        "transform": {"rotation": fit.rotation.tolist(), "translation": fit.translation.round(6).tolist(),
                      "rms_m": round(fit.rms, 6), "candidates": fit.candidates, "hints": fit.hints,
                      "residuals_m": {k: round(v, 6) for k, v in fit.residuals.items()},
                      "wheel_objects": [c["names"] for c in clusters]},
        "total_tris": sum(o["tris"] for o in inventory["objects"] if o["type"] == "MESH"),
        "excluded": sorted(excluded),
        "dropped": dict(sorted(dropped.items())),
        "unmatched": sorted(unmatched, key=lambda x: -x[1]),
        "objects": objects,
        "materials": {t: {w: int(n) for w, n in sorted(v.items())} for t, v in sorted(summary.items())},
        "targets": targets,
        "cad": rules.cad,
        "floating": [{"id": fid, "match": rx.pattern, "reason": why} for fid, rx, why in rules.floating],
    }


def sides(plan_data):
    # The groups that must stay on one side of the centre line: "left" (y >= 0) or "right" (y <= 0).
    out = {}
    for o in plan_data["objects"].values():
        for side, group in o.get("halves", {}).items():
            if out.setdefault(group, side) != side:
                raise RulesError(f"group {group} is the {out[group]} half of one part and the {side} half of another")
    return dict(sorted(out.items()))


def plan_groups(plan_data):
    # A part that extract.py cuts at y = 0 puts a half in each group, also where no other part is in that group.
    return {o["group"] for o in plan_data["objects"].values()} | set(sides(plan_data))


def group_table(plan_data):
    rows = {}
    for o in plan_data["objects"].values():
        r = rows.setdefault(o["group"], {"objects": 0, "before": 0, "planned": 0.0})
        r["objects"] += 1
        r["before"] += o["tris"]
        r["planned"] += o["tris"] * o["ratio"]
    return {g: {**v, "planned": int(round(v["planned"]))} for g, v in sorted(rows.items())}


def write_spec(template, groups, parts_dir, template_parts=None):
    meshes = []
    for m in template["meshes"]:
        if Path(m["source"]).stem in groups:
            meshes.append(m)
        elif m.get("fallback") and template_parts is not None:
            # The scene has no such part, for example no driver, so the template's own GLB stands in.
            meshes.append({**m, "source": str((Path(template_parts) / m["source"]).resolve())})
    return {**{k: v for k, v in template.items() if k != "meshes"}, "source_dir": str(parts_dir), "meshes": meshes}
