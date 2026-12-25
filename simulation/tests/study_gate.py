"""What CI can see of a good study. simulation/docs/studies.md says what it cannot see."""

import ast
import io
import re
import tokenize
from collections.abc import Mapping
from pathlib import Path

import yaml

from tools import readme

FROM_RUN = ("readme.json#question", "readme.json#answer", "readme.json#checks")
FROM_PROVENANCE = ("provenance.json#utc", "provenance.json#vehicle/", "provenance.json#bobsim/sha", "provenance.json#boblib/sha")
ONE_PAGE_WORDS = 700
CODE_DIGITS = 3


def _words(text):
    return " ".join(str(text).split())


def _record(study):
    text = (study / "README.md").read_text(encoding="utf-8")
    markers = readme.markers(text)
    if readme.value(study, "provenance.json#study") != study.name:
        yield f"provenance.json is the record of another study. Run make study S={study.name}."
    for start in (*FROM_RUN, *FROM_PROVENANCE):
        if not any(ref.startswith(start) and body for ref, body in markers):
            yield f"README.md does not show {start}. Copy the marker from tools/study_template/README.md."
    for ref, body in markers:
        if ref.startswith("provenance.json#") and body != readme.value(study, ref):
            yield f"README.md and provenance.json do not agree on {ref}. Commit both files from the same make study."
    words = sum(any(map(str.isalnum, word)) for word in re.sub(r"<!--.*?-->", "", text, flags=re.S).split())
    if words > ONE_PAGE_WORDS:
        yield f"README.md has {words} words, more than the {ONE_PAGE_WORDS} of one page. Move detail to details.md."


def _unsourced(node, path=""):
    if isinstance(node, Mapping):
        if "value" in node and not (node.get("status") and node.get("source")):
            yield path
        for key, child in node.items():
            yield from _unsourced(child, f"{path}/{key}" if path else str(key))
    elif isinstance(node, list):
        for index, child in enumerate(node):
            yield from _unsourced(child, f"{path}/{index}")


def _inputs(study):
    data = yaml.safe_load((study / "study.yml").read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        yield "study.yml is not a mapping of keys to values."
        return
    for key in ("question", "decision", "rule"):
        if not data.get(key):
            yield f"study.yml has no {key}."
    shown = dict(readme.markers((study / "README.md").read_text(encoding="utf-8"))).get("readme.json#question")
    if shown and _words(shown) != _words(data.get("question", "")):
        yield "study.yml asks another question than the one that README.md answers. Run make study."
    assumptions = data.get("assumptions") or {}
    if not isinstance(assumptions, Mapping):
        yield "study.yml: assumptions is not a mapping of names to {value, status, source}."
        return
    for name, entry in assumptions.items():
        if not (isinstance(entry, Mapping) and "value" in entry):
            yield f"study.yml: assumptions/{name} is not {{value, status, source}}."
    for path in _unsourced(data):
        yield f"study.yml: {path} has no status or no source."


def _digits(number):
    if not re.fullmatch(r"[\d_]*\.[\d_]*(e[-+]?\d+)?|[\d_]+e[-+]?\d+", number.lower()):
        return 0
    mantissa = number.lower().split("e")[0].replace("_", "").replace(".", "")
    return len(mantissa.strip("0"))


def _code(study):
    for path in sorted(study.rglob("*.py")):
        source = path.read_text(encoding="utf-8-sig")
        name = path.relative_to(study).as_posix()
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.NUMBER and _digits(token.string) > CODE_DIGITS:
                yield (
                    f"{name}:{token.start[0]}: {token.string} is data. Read it from the vehicle file, put it in study.yml "
                    "with its source, or take a unit constant from scipy.constants."
                )
        for node in ast.walk(ast.parse(source)):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else [a.name for a in getattr(node, "names", ())]
            if isinstance(node, (ast.Import, ast.ImportFrom)) and any(n.split(".")[0] == "studies" for n in names):
                yield f"{name}:{node.lineno}: a study must not import a study. Move the shared code to tools/."


def _todo(study):
    for path in sorted(study.rglob("*")):
        if path.suffix in {".md", ".yml", ".py"} and re.search(r"\bTODO\b", path.read_text(encoding="utf-8")):
            yield f"{path.relative_to(study).as_posix()} has a TODO."


def problems(study: Path) -> list[str]:
    missing = [name for name in ("README.md", "study.yml", "run.py", "provenance.json") if not (study / name).is_file()]
    if missing:
        return [f"{', '.join(missing)} is missing. Run make study S={study.name}, then commit the study folder."]
    found = []
    for rule in (_record, _inputs, _code, _todo):
        try:
            found += rule(study)
        except (ValueError, SyntaxError, yaml.YAMLError, tokenize.TokenError) as error:
            found.append(f"The study gate cannot read {study.name}: {error}")
    return found
