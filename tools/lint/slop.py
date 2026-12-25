#!/usr/bin/env python3
"""Fail on a Python function that is a copy, or that nothing uses. See README.md."""

import ast
import copy
import re
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping
from pathlib import Path

# A shorter body is often the only way to write something.
MIN_STATEMENTS = 8
SKIP = ("autonomy/", "simulation/bobsim", ".")
GENERATED = ("_pb2.py", "_pb2_grpc.py")
DATA = (".json", ".jsonl", ".csv", ".lock", ".svg")
# Python, a test runner or a docs hook calls these by their name.
CALLED_BY_NAME = re.compile(r"__\w+__$|test|setup|teardown|pytest_|on_|main$", re.I)
FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)


class _Neutral(ast.NodeTransformer):
    """Rename each local name by its order of use, so that a renamed copy is still a copy."""

    def __init__(self, local):
        self.names, self.local = {}, local

    def _name(self, name):
        return self.names.setdefault(name, f"v{len(self.names)}") if name in self.local else name

    def visit_Name(self, node):
        node.id = self._name(node.id)
        return node

    def visit_arg(self, node):
        node.arg, node.annotation = self._name(node.arg), None
        return node


def _body(function):
    return function.body[1:] if ast.get_docstring(function) else function.body


def _statements(function):
    """The kind of each statement. It is quick, so only functions that agree on it get a full comparison."""
    kinds, queue = [], list(_body(function))
    while queue:
        node = queue.pop()
        kinds.append(type(node).__name__)
        for block in ("body", "orelse", "finalbody", "handlers", "cases"):
            queue.extend(getattr(node, block, ()))
    return tuple(kinds)


def _shape(function):
    function = copy.deepcopy(function)
    function.body = _body(function)
    local = {node.arg for node in ast.walk(function) if isinstance(node, ast.arg)}
    local |= {node.id for node in ast.walk(function) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
    neutral = _Neutral(local).visit(function)
    return ast.dump(neutral.args) + "".join(ast.dump(statement) for statement in neutral.body)


def _marked(sources, mark):
    pattern = re.compile(rf"^\s*(?:async )?(?:def|class) .*#.*\b{mark}: *\S")
    return {
        f"{path}:{number}"
        for path, source in sources.items()
        for number, line in enumerate(source.splitlines(), 1)
        if pattern.match(line)
    }


def copies(sources: Mapping[str, str]) -> list[str]:
    """`sources` holds the text of each Python file by its path."""
    alike, groups, marked = defaultdict(list), defaultdict(dict), _marked(sources, "copy-ok")
    for path, source in sources.items():
        for node in ast.walk(ast.parse(source, path)):
            # Each script has its own main, and a script cannot import that of another.
            if isinstance(node, FUNCTION) and node.name != "main" and len(kinds := _statements(node)) >= MIN_STATEMENTS:
                alike[kinds].append((path, node))
    for functions in alike.values():
        if len({path for path, _ in functions}) > 1:
            for path, node in functions:
                groups[_shape(node)].setdefault(path, (f"{path}:{node.lineno}", node.name))
    found = []
    for group in (group.values() for group in groups.values() if len(group) > 1):
        bare = [f"{place} {name}" for place, name in group if place not in marked]
        if len(bare) > 1:
            found.append(f"{bare[0]} is the same function as {', '.join(bare[1:])}. Keep one and import it, or mark the copy '# copy-ok: <why>'.")
    return sorted(found)


def _definitions(body):
    for node in body:
        if isinstance(node, (*FUNCTION, ast.ClassDef)) and not node.decorator_list:
            # A base class can call a method or find a subclass, so leave those out.
            if isinstance(node, ast.ClassDef) and (node.bases or node.keywords):
                continue
            yield node
            if isinstance(node, ast.ClassDef):
                yield from _definitions(node.body)


def unused(sources: Mapping[str, str], words: Mapping[str, int]) -> list[str]:
    """`words` counts each identifier in every file of the repo, so a use in a doc or a script counts."""
    marked, found = _marked(sources, "unused-ok"), []
    for path, source in sources.items():
        for node in _definitions(ast.parse(source, path).body):
            if words[node.name] > 1 or CALLED_BY_NAME.match(node.name):
                continue
            if (place := f"{path}:{node.lineno}") not in marked:
                found.append(f"{place} {node.name} is not used anywhere in the repo. Delete it, or mark it '# unused-ok: <why>'.")
    return sorted(found)


def count_words(texts) -> Counter:
    words = Counter()
    for text in texts:
        words.update(re.findall(r"[A-Za-z_]\w*", text))
    return words


def _tracked(root):
    names = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True, text=True).stdout
    for name in filter(None, names.split("\0")):
        path = root / name
        if name.endswith(DATA) or path.is_symlink() or not path.is_file():
            continue
        data = path.read_bytes()
        if b"\0" not in data:
            yield name, data.decode("utf-8-sig", "replace")


def main():
    texts = dict(_tracked(Path(__file__).resolve().parents[2]))
    sources = {
        name: text for name, text in texts.items()
        if name.endswith(".py") and not name.startswith(SKIP) and not name.endswith(GENERATED)
    }
    found = []
    for name in list(sources):
        try:
            ast.parse(sources[name])
        except SyntaxError as error:
            found.append(f"{name}:{error.lineno or 1} does not parse: {error.msg}.")
            del sources[name]
    found += copies(sources) + unused(sources, count_words(texts.values()))
    for problem in found:
        file, line = re.match(r"(.+?):(\d+) ", problem).groups()
        print(f"::error file={file},line={line}::{problem}")
    return bool(found)


if __name__ == "__main__":
    sys.exit(main())
