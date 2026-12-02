"""Generates an area's architecture page from a curated model plus facts read from code.

Prototype. A person writes `architecture.toml` next to the code: the boxes,
their groups and which code elements each box owns. The extractor reads the
code. This script maps every code element onto a box (a reflexion model),
derives the arrows from the code, and writes `ARCHITECTURE.md` with a
Mermaid diagram that GitHub and the docs site both render.

    python3 tools/arch/arch.py autonomy/ros2            # write ARCHITECTURE.md
    python3 tools/arch/arch.py autonomy/ros2 --check    # write nothing, report drift

`--check` exits 1 when the committed page is stale or the model has a
finding. Findings are things only a person can decide: a new node no box
owns, a box that owns nothing, or a dynamic topic name nobody explained.
"""

import argparse
import fnmatch
import sys
import tomllib
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import extract_ros

REPO = Path(__file__).resolve().parents[2]
MAX_LABEL_TOPICS = 3


def load_model(area):
    return tomllib.loads((area / "architecture.toml").read_text(encoding="utf-8"))


def _owner(node_id, components):
    hits = [c["id"] for c in components if any(fnmatch.fnmatchcase(node_id, p) for p in c.get("nodes", []))]
    return hits


def reflect(model, facts):
    """Maps facts onto the model. Returns (edges, findings)."""
    comps = model["component"]
    findings = []
    owner = {}
    for node_id, where in sorted(facts.nodes.items()):
        hits = _owner(node_id, comps)
        if not hits:
            findings.append(f"new node `{node_id}` ({where}) is in no box. Add it to a component's `nodes` in architecture.toml.")
        elif len(hits) > 1:
            findings.append(f"node `{node_id}` is in more than one box: {', '.join(hits)}.")
        else:
            owner[node_id] = hits[0]
    for c in comps:
        if not c.get("external") and not any(owner.get(n) == c["id"] for n in facts.nodes):
            findings.append(f"box `{c['id']}` owns no node in the code. Remove it or mark it `external = true`.")

    ids = {c["id"] for c in comps}
    for v in model.get("view", []):
        for cid in v["components"]:
            if cid not in ids:
                findings.append(f"view `{v['title']}` names box `{cid}`, which does not exist.")

    acks = model.get("unresolved", [])
    used = set()
    for ep in facts.endpoints:
        if ep.topic is not None:
            continue
        path, expr = ep.where.rsplit(":", 1)[0], ep.how.removeprefix("unresolved: ")
        match = [i for i, a in enumerate(acks) if a["file"] == path and a["expr"] == expr]
        if match:
            used.update(match)
        else:
            findings.append(f"topic name `{expr}` at {ep.where} is built at runtime. Add an `[[unresolved]]` entry that says where it is wired.")
    for i, a in enumerate(acks):
        if i not in used:
            findings.append(f"`[[unresolved]]` entry for `{a['expr']}` in {a['file']} matches no code. Remove it.")

    hidden = model.get("hide", {}).get("topics", [])
    pubs, subs = defaultdict(set), defaultdict(set)
    for ep in facts.endpoints:
        if ep.topic is None or ep.node not in owner or any(fnmatch.fnmatchcase(ep.topic, h) for h in hidden):
            continue
        (pubs if ep.direction == "pub" else subs)[ep.topic].add(owner[ep.node])
    for c in comps:
        for t in c.get("publishes", []):
            pubs[t].add(c["id"])
        for t in c.get("subscribes", []):
            subs[t].add(c["id"])
    # A read with no writer anywhere is a broken wire: a renamed or removed topic.
    hidden_all = hidden + model.get("hide", {}).get("unpaired", [])
    for ep in facts.endpoints:
        if ep.direction == "sub" and ep.topic and ep.topic not in pubs and not any(fnmatch.fnmatchcase(ep.topic, h) for h in hidden_all):
            findings.append(f"`{ep.node}` reads `{ep.topic}` ({ep.where}) but nothing writes it. Fix the name or add the writer as an external box.")

    hubs = set(model.get("diagram", {}).get("hubs", []))
    edges = defaultdict(set)
    for topic, srcs in pubs.items():
        if topic in hubs:
            for s in srcs:
                edges[(s, _hub_id(topic))].add("")
            for d in subs.get(topic, ()):
                edges[(_hub_id(topic), d)].add("")
            continue
        for s in srcs:
            for d in subs.get(topic, ()):
                if s != d:
                    edges[(s, d)].add(topic)
    return dict(sorted(edges.items())), findings


def _hub_id(topic):
    return "hub_" + topic.strip("/").replace("/", "_")


def _short(topic, strip):
    return topic.removeprefix(strip)


def _mermaid(model, edges, keep):
    d = model["diagram"]
    strip = d.get("strip_prefix", "")
    hub_ids = {_hub_id(h): h for h in d.get("hubs", [])}
    # A hub is shown when at least one kept box writes it and one kept box reads it.
    shown_hubs = {
        h for h in hub_ids
        if any(t == h and s in keep for (s, t) in edges) and any(s == h and t in keep for (s, t) in edges)
    }
    nodes = keep | shown_hubs
    out = ["```mermaid", f"flowchart {d.get('direction', 'LR')}", "    classDef external stroke-dasharray: 6 4"]
    for g in model.get("group", []):
        members = [c for c in model["component"] if c.get("group") == g["id"] and c["id"] in keep]
        if members:
            out.append(f'    subgraph {g["id"]}["{g["label"]}"]')
            out += [f"        {_box(c)}" for c in members]
            out.append("    end")
    out += [f"    {_box(c)}" for c in model["component"] if not c.get("group") and c["id"] in keep]
    out += [f'    {h}(["{_short(hub_ids[h], strip)}"])' for h in sorted(shown_hubs)]
    for (s, t), topics in edges.items():
        if s not in nodes or t not in nodes:
            continue
        names = sorted(_short(x, strip) for x in topics if x)
        if not names:
            out.append(f"    {s} --> {t}")
            continue
        label = "<br>".join(names) if len(names) <= MAX_LABEL_TOPICS else f"{len(names)} topics"
        out.append(f'    {s} -- "{label}" --> {t}')
    out.append("```")
    return out


def render(model, edges, findings, area):
    d = model["diagram"]
    comps = {c["id"]: c for c in model["component"]}
    out = [
        "<!-- Generated by tools/arch/arch.py from architecture.toml and the code. Do not edit. -->",
        "",
        f"# {d['title']}",
        "",
        d.get("lead", "").strip(),
        "",
    ]
    views = model.get("view") or [{"title": "All boxes", "components": list(comps)}]
    for v in views:
        out += [f"## {v['title']}", ""]
        if v.get("lead"):
            out += [v["lead"].strip(), ""]
        out += _mermaid(model, edges, set(v["components"]))
        out.append("")
    out += ["## Connections", "", "| From | To | Topics |", "| --- | --- | --- |"]
    for (s, t), topics in edges.items():
        if s in comps and t in comps:
            out.append(f"| {comps[s]['label']} | {comps[t]['label']} | {', '.join(f'`{x}`' for x in sorted(topics))} |")
    out += ["", "## Boxes", "", "| Box | Owns |", "| --- | --- |"]
    for c in model["component"]:
        owns = ", ".join(f"`{n}`" for n in c.get("nodes", [])) or "outside this repo"
        out.append(f"| {c['label']} | {owns} |")
    out.append("")
    return "\n".join(out)


def _box(c):
    text = c["label"] + (f"<br><small>{c['note']}</small>" if c.get("note") else "")
    return f'{c["id"]}["{text}"]' + (":::external" if c.get("external") else "")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("area", type=Path)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    area = (REPO / args.area).resolve()
    model = load_model(area)
    facts = extract_ros.extract(area / model["extract"]["ros_src"], REPO)
    for d in model["extract"].get("bridge_configs", []):
        extract_ros.extract_bridges(area / d, REPO, facts)
    edges, findings = reflect(model, facts)
    page = render(model, edges, findings, area)
    target = area / "ARCHITECTURE.md"
    for f in findings:
        print(f"finding: {f}")
    if args.check:
        current = target.read_text(encoding="utf-8").replace("\r\n", "\n") if target.exists() else ""
        stale = current != page
        if stale:
            print(f"stale: {target.relative_to(REPO)} differs from the code. Run python3 tools/arch/arch.py {args.area}")
        return 1 if (stale or findings) else 0
    target.write_text(page, encoding="utf-8", newline="\n")
    print(f"wrote {target.relative_to(REPO)}: {len(edges)} arrows, {len(findings)} findings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
