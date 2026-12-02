"""Static ROS 2 graph extractor for the colcon workspace in autonomy/ros2.

Reads Python source only. It does not import rclpy or run a node, so it runs
on Windows and Linux in CI with the standard library.

For each rclpy Node subclass it finds the node name and every
create_publisher / create_subscription call. A topic name resolves when it
is a string literal, a module-level string constant, or a declared parameter
with a string default. Anything else is reported as unresolved with its
file and line, so a reader sees exactly what the model has to account for.
"""

import ast
from dataclasses import dataclass, field
from pathlib import Path

PUB_SUB = {"create_publisher": "pub", "create_subscription": "sub"}
SKIP_DIRS = {"test", "tests", "build", "install", "log", "__pycache__"}


@dataclass
class Endpoint:
    node: str  # "<package>/<node name>"
    topic: str | None  # None when unresolved
    direction: str  # "pub" or "sub"
    msg_type: str
    where: str  # "path:line"
    how: str  # "literal", "constant", "param-default", "unresolved: <expr>"


@dataclass
class Facts:
    nodes: dict[str, str] = field(default_factory=dict)  # node id -> "path:line"
    endpoints: list[Endpoint] = field(default_factory=list)


def _module_constants(tree):
    consts = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
            for t in stmt.targets:
                if isinstance(t, ast.Name):
                    consts[t.id] = stmt.value.value
    return consts


def _param_defaults(cls):
    """Returns {param name: string default} for declare_parameter calls in a class."""
    out = {}
    for call in ast.walk(cls):
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "declare_parameter":
            args = call.args
            if len(args) >= 2 and isinstance(args[0], ast.Constant) and isinstance(args[1], ast.Constant):
                if isinstance(args[1].value, str):
                    out[args[0].value] = args[1].value
    return out


def _param_name(expr):
    """The parameter name for self.get_parameter('x').value or a param('x') helper."""
    if isinstance(expr, ast.Attribute) and expr.attr == "value":
        expr = expr.value
    if isinstance(expr, ast.Call) and expr.args and isinstance(expr.args[0], ast.Constant):
        f = expr.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        if name in ("get_parameter", "param") or "param" in name:
            return expr.args[0].value
    return None


def _local_assignments(cls):
    """Returns {name: expr} for simple `name = expr` assignments inside a class's methods."""
    out = {}
    for stmt in ast.walk(cls):
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            out.setdefault(stmt.targets[0].id, stmt.value)
    return out


def _resolve(expr, consts, params, locals_=None, depth=0):
    if isinstance(expr, ast.Name) and locals_ and expr.id in locals_ and depth < 3:
        return _resolve(locals_[expr.id], consts, params, locals_, depth + 1)
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value, "literal"
    if isinstance(expr, ast.Name) and expr.id in consts:
        return consts[expr.id], "constant"
    name = _param_name(expr)
    if name is not None and name in params:
        return params[name], "param-default"
    return None, "unresolved: " + ast.unparse(expr)


def _arg_defaults(cls):
    """Returns {arg name: string default} for the class's __init__ signature."""
    for fn in cls.body:
        if isinstance(fn, ast.FunctionDef) and fn.name == "__init__":
            args = fn.args.args[len(fn.args.args) - len(fn.args.defaults):]
            return {a.arg: d.value for a, d in zip(args, fn.args.defaults, strict=True) if isinstance(d, ast.Constant)}
    return {}


def _node_name(cls):
    defaults = _arg_defaults(cls)
    for call in ast.walk(cls):
        if (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "__init__"
            and isinstance(call.func.value, ast.Call)
            and getattr(call.func.value.func, "id", "") == "super"
        ):
            if call.args and isinstance(call.args[0], ast.Constant):
                return call.args[0].value
            if call.args and isinstance(call.args[0], ast.Name):
                return defaults.get(call.args[0].id)
            return None
    return None


def _base_names(cls):
    return {getattr(b, "id", None) or getattr(b, "attr", None) for b in cls.bases}


def _node_classes(trees):
    """Names of classes that subclass rclpy Node, directly or through another node class in the workspace."""
    known = {"Node"}
    classes = [c for t in trees for c in ast.walk(t) if isinstance(c, ast.ClassDef)]
    grew = True
    while grew:
        grew = False
        for c in classes:
            if c.name not in known and _base_names(c) & known:
                known.add(c.name)
                grew = True
    return known - {"Node"}


def extract(src_root: Path, repo_root: Path) -> Facts:
    facts = Facts()
    files = []
    for py in sorted(src_root.rglob("*.py")):
        rel = py.relative_to(src_root)
        if not any(part in SKIP_DIRS for part in rel.parts):
            files.append((py, ast.parse(py.read_text(encoding="utf-8"), filename=str(py))))
    node_classes = _node_classes([t for _, t in files])
    for py, tree in files:
        package = py.relative_to(src_root).parts[0]
        consts = _module_constants(tree)
        path = py.relative_to(repo_root).as_posix()
        for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name in node_classes]:
            name = _node_name(cls) or f"<dynamic {cls.name}>"
            node_id = f"{package}/{name}"
            facts.nodes.setdefault(node_id, f"{path}:{cls.lineno}")
            params = _param_defaults(cls)
            locals_ = _local_assignments(cls)
            for call in ast.walk(cls):
                if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)):
                    continue
                direction = PUB_SUB.get(call.func.attr)
                if direction is None or len(call.args) < 2:
                    continue
                topic, how = _resolve(call.args[1], consts, params, locals_)
                msg = ast.unparse(call.args[0])
                facts.endpoints.append(Endpoint(node_id, topic, direction, msg, f"{path}:{call.lineno}", how))
    return facts


def extract_bridges(config_dir: Path, repo_root: Path, facts: Facts) -> None:
    """Adds each ros_gz_bridge YAML as a node that writes GZ_TO_ROS topics and reads ROS_TO_GZ ones.

    The files are flat lists of string keys, so a line parser is enough and keeps
    this tool free of third-party packages.
    """
    for cfg in sorted(config_dir.glob("ros_gz*_bridge.yaml")):
        node_id = f"ros_gz_bridge/{cfg.stem}"
        path = cfg.relative_to(repo_root).as_posix()
        facts.nodes.setdefault(node_id, f"{path}:1")
        entry, start = {}, 0
        lines = cfg.read_text(encoding="utf-8").splitlines() + ["- "]
        for n, line in enumerate(lines, 1):
            text = line.split("#", 1)[0].strip()
            if text.startswith("- ") or text == "-":
                if "ros_topic_name" in entry:
                    gz_to_ros = entry.get("direction", "BIDIRECTIONAL") in ("GZ_TO_ROS", "BIDIRECTIONAL")
                    ros_to_gz = entry.get("direction", "BIDIRECTIONAL") in ("ROS_TO_GZ", "BIDIRECTIONAL")
                    for direction, on in (("pub", gz_to_ros), ("sub", ros_to_gz)):
                        if on:
                            facts.endpoints.append(Endpoint(
                                node_id, entry["ros_topic_name"], direction,
                                entry.get("ros_type_name", "?"), f"{path}:{start}", "bridge-yaml"))
                entry, start = {}, n
                text = text[1:].strip()
            if ":" in text:
                key, value = (p.strip() for p in text.split(":", 1))
                entry[key] = value.strip('"')
