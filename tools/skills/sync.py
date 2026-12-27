"""Writes the agent skill stubs in .claude/skills and .agents/skills from each docs/skills/<name>/SKILL.md.

`--check` writes nothing and fails when a committed stub differs. See README.md.
"""

import argparse
import fnmatch
import os
import re
import shutil
import sys
from pathlib import Path

STUB_DIRS = (".claude/skills", ".agents/skills")
# Folder names that find_skills never enters. A folder with a .git entry (a submodule) is pruned too.
PRUNED = (".*", "bazel-*", "node_modules", "out", "site")
FIX_COMMAND = "python3 tools/skills/sync.py"
REPO_ROOT = Path(__file__).resolve().parents[2]
# Limits from the Agent Skills spec, https://agentskills.io/specification.
NAME_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
NAME_MAX = 64
DESCRIPTION_MAX = 1024


class SkillError(Exception):
    """A SKILL.md that the script cannot make a stub from."""


def read_text(path):
    """The file's text with LF line endings."""
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def pruned(path):
    """True for a folder that holds no lhre skill: tool state, build output or a submodule."""
    return any(fnmatch.fnmatchcase(path.name, p) for p in PRUNED) or (path / ".git").exists()


def find_skills(root):
    """Returns {name: repo-relative SKILL.md path} for each docs/skills/<name>/SKILL.md."""
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        dirnames[:] = [d for d in dirnames if not pruned(here / d)]
        parts = here.relative_to(root).parts
        if "SKILL.md" in filenames and parts[-3:-1] == ("docs", "skills"):
            found.append(Path(*parts, "SKILL.md").as_posix())
    skills = {}
    for rel in sorted(found):
        name = Path(rel).parent.name
        if name in skills:
            raise SkillError(f"{rel}: skill name '{name}' is also used by {skills[name]}")
        skills[name] = rel
    if not skills:
        # With no skill, sync would delete every stub.
        raise SkillError(f"{root}: no docs/skills/<name>/SKILL.md here. Is this the repo root?")
    return skills


def fields(lines):
    """Returns {key: value} for the top-level keys of a frontmatter block. An indented line continues a value."""
    found = {}
    key = None
    for line in lines:
        match = re.fullmatch(r"([A-Za-z0-9_-]+):\s*(.*)", line)
        if match:
            key = match[1]
            # A block scalar such as `description: >-` starts its value on the next line.
            found[key] = "" if re.fullmatch(r"[>|][+-]?", match[2].strip()) else match[2]
        elif key and line.strip():
            found[key] = f"{found[key]} {line.strip()}"
    return {k: v.strip().strip("'\"") for k, v in found.items()}


def check_frontmatter(rel, values):
    """Raises SkillError if `name` or `description` breaks the Agent Skills spec."""
    folder = Path(rel).parent.name
    name = values.get("name", "")
    description = values.get("description", "")
    if name != folder:
        raise SkillError(f"{rel}: name '{name}' must match the folder name '{folder}'.")
    if len(name) > NAME_MAX or not NAME_RE.fullmatch(name):
        raise SkillError(
            f"{rel}: name '{name}' must have {NAME_MAX} characters or fewer:"
            " lowercase letters and numbers, with single hyphens between them."
        )
    if not description:
        raise SkillError(f"{rel}: no description. Agents choose a skill by its description.")
    if len(description) > DESCRIPTION_MAX:
        raise SkillError(f"{rel}: description has {len(description)} characters. The limit is {DESCRIPTION_MAX}.")


def stub_text(root, rel):
    """The stub for the skill at `rel`: its frontmatter, then a pointer."""
    lines = read_text(root / rel).split("\n")
    if lines[0] != "---" or "---" not in lines[1:]:
        raise SkillError(f"{rel}: no frontmatter. The file must start with a '---' block.")
    end = lines.index("---", 1)
    check_frontmatter(rel, fields(lines[1:end]))
    frontmatter = "\n".join(lines[: end + 1])
    return f"{frontmatter}\n\nRead `{rel}` in full, then follow it. That file is the skill.\n"


def expected_stubs(root):
    """Returns {repo-relative stub path: text} for both stub folders."""
    stubs = {}
    for name, rel in find_skills(root).items():
        text = stub_text(root, rel)
        for stub_dir in STUB_DIRS:
            stubs[f"{stub_dir}/{name}/SKILL.md"] = text
    return stubs


def present_stubs(root):
    """Returns the repo-relative paths of every file in the stub folders."""
    paths = set()
    for stub_dir in STUB_DIRS:
        base = root / stub_dir
        if base.is_dir():
            paths.update(p.relative_to(root).as_posix() for p in base.rglob("*") if not p.is_dir())
    return paths


def problems(root):
    """Returns [(path, message)] for each stale, missing or extra stub."""
    expected = expected_stubs(root)
    present = present_stubs(root)
    found = []
    for path in sorted(expected.keys() | present):
        if path not in present:
            found.append((path, "missing stub"))
        elif path not in expected:
            found.append((path, "extra file: no skill matches it"))
        elif read_text(root / path) != expected[path]:
            found.append((path, "stale stub: it differs from its SKILL.md"))
    return found


def remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def sync(root):
    """Writes every stub and removes everything else in the stub folders."""
    expected = expected_stubs(root)
    for stub_dir in STUB_DIRS:
        base = root / stub_dir
        if not base.is_dir():
            continue
        for entry in base.iterdir():
            if entry.is_symlink() or f"{stub_dir}/{entry.name}/SKILL.md" not in expected:
                remove(entry)
            elif entry.is_dir():
                for extra in entry.iterdir():
                    if extra.name != "SKILL.md":
                        remove(extra)
    for path, text in expected.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        # A CRLF checkout of a correct stub is left alone.
        if not target.is_file() or read_text(target) != text:
            target.write_bytes(text.encode("utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="repo root (default: the repo of this script)")
    parser.add_argument("--check", action="store_true", help="write nothing, and exit 1 if a stub differs")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        if not args.check:
            sync(root)
            return 0
        found = problems(root)
    except SkillError as err:
        print(f"::error::{err}", file=sys.stderr)
        return 1
    for path, message in found:
        print(f"::error file={path}::{message}")
    if found:
        print(f"Skill stubs are out of date. Run `{FIX_COMMAND}`, then commit the result.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
