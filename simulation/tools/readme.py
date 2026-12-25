import json
import math
import re
import shutil
import sys
from pathlib import Path

BLOCK = re.compile(r"<!-- out:(?P<ref>[^ ]+) -->(?P<body>.*?)<!-- /out -->", re.S)
IMAGE = re.compile(r"!\[[^\]]*\]\((?P<name>[^)/]+\.(?:png|svg))\)")
ANSWER = "readme.json#answer"
PROVENANCE = "provenance.json"


class MissingValue(ValueError):
    pass


def _empty(data):
    if data is None:
        return "null"
    if isinstance(data, float) and math.isnan(data):
        return "NaN"
    items = data.values() if isinstance(data, dict) else data if isinstance(data, list) else ()
    return next(filter(None, map(_empty, items)), None)


def value(out_dir, ref):
    name, _, rest = ref.partition("#")
    path = out_dir / name
    if not path.is_file():
        raise MissingValue(f"out:{ref}: {path} does not exist.")
    if not rest:
        text = path.read_text(encoding="utf-8").rstrip("\n")
        return text if path.suffix == ".md" else f"```{path.suffix.lstrip('.')}\n{text}\n```"
    keys, _, spec = rest.partition("|")
    data = json.loads(path.read_text(encoding="utf-8"))
    for key in keys.split("/"):
        try:
            data = data[int(key) if isinstance(data, list) else key]
        except (KeyError, IndexError, ValueError, TypeError):
            raise MissingValue(f"out:{ref}: {path.name} has no value at {keys}.") from None
    if empty := _empty(data):
        raise MissingValue(f"out:{ref}: {path.name} has {empty} at {keys}. Fix run.py or remove the marker.")
    try:
        shown = format(data, spec)
    except (TypeError, ValueError) as error:
        raise MissingValue(f"out:{ref}: {error}.") from None
    return shown.replace("-", "−") if spec and isinstance(data, (int, float)) else shown


def markers(text):
    return [(match["ref"], match["body"].strip()) for match in BLOCK.finditer(text)]


def _render(text, out_dir):
    def one(match):
        new = value(out_dir, match["ref"])
        body = f"\n\n{new}\n\n" if match["body"].startswith("\n") else new
        return f"<!-- out:{match['ref']} -->{body}<!-- /out -->"

    return BLOCK.sub(one, text)


def compare_answers(old, new):
    if old is None or old == "TODO":
        return f"First answer: {new}"
    if old == new:
        return f"Same answer: {new}"
    return f"THE ANSWER CHANGED. A person must read this result before it merges.\n  old: {old}\n  new: {new}"


def fill(study, out_dir):
    old = {page: page.read_text(encoding="utf-8") for page in sorted(study.glob("*.md"))}
    new = {page: _render(text, out_dir) for page, text in old.items()}
    for page, text in new.items():
        if text != old[page]:
            page.write_text(text, encoding="utf-8", newline="\n")
        for match in IMAGE.finditer(text):
            figure = out_dir / match["name"]
            if figure.exists():
                shutil.copyfile(figure, study / match["name"])
    if (out_dir / PROVENANCE).is_file():
        shutil.copyfile(out_dir / PROVENANCE, study / PROVENANCE)
    record = study / "README.md"
    if record in new and (answer := dict(markers(new[record])).get(ANSWER)):
        return compare_answers(dict(markers(old[record])).get(ANSWER), answer)
    return None


if __name__ == "__main__":
    try:
        verdict = fill(Path(sys.argv[1]), Path(sys.argv[2]))
    except MissingValue as error:
        print(f"readme.py: {sys.argv[1]}: {error}", file=sys.stderr)
        sys.exit(1)
    if verdict:
        print(verdict)
