"""Fails when a Markdown doc names a repo path, a link or a make target that does not exist.

Docs drift when code moves, because nothing fails. This check reads every
Markdown file in the repo and reports three kinds of dead reference:

- A relative Markdown link to a file that does not exist.
- A repo path in backticks, such as `common/vehicle_io.py`, that matches no
  file or folder.
- A `make <target>` in code that matches no target in any makefile.

It uses only the standard library and needs no network. git lists the files.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

IGNORE_FILE = ".docs-check-ignore"
# A backticked token is a path only if it has a slash and ends in one of these, or in a slash.
PATH_SUFFIXES = (
    ".py", ".md", ".yml", ".yaml", ".json", ".toml", ".mo", ".mos", ".csv", ".txt",
    ".sh", ".ts", ".tsx", ".js", ".vue", ".cc", ".cpp", ".h", ".hpp", ".c", ".bzl",
    ".bazel", ".ioc", ".textproto", ".proto", ".cfg", ".ini", ".lock",
)  # fmt: skip
# These characters mark a pattern or a placeholder, not one real path.
PLACEHOLDER = re.compile(r"[*?<>{}$|\s\[\]=()]|\.\.\.")
LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
INLINE_CODE = re.compile(r"(`+)(.+?)\1")
MAKE_CALL = re.compile(r"(?:^|[\s(])make\s+(.*)")
# A target can hold a slash, as in `make out/image.bin`.
TARGET = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.%/-]*")
# make options whose value is the next word.
MAKE_VALUE_OPTIONS = ("-C", "-f", "-I", "-o", "-W", "--directory", "--file")
MAKE_RULE = re.compile(r"^([A-Za-z0-9_.%/-][A-Za-z0-9_.%/\s-]*?)\s*::?(?!=)")
# Leading ./ and ../ parts. A dot folder such as .github keeps its dot.
RELATIVE_PREFIX = re.compile(r"^(?:\.\.?/)+")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.I)


@dataclass(frozen=True)
class Problem:
    path: str
    line: int
    message: str


@dataclass
class Repo:
    """What the check knows about the repo. Tests make one by hand, without git."""

    root: Path
    files: list[str]  # this repo's files; the check reads the Markdown files among them
    nested: list[str]  # files of checked-out submodules; docs can point into them
    submodules: list[str]  # every submodule path, checked out or not
    complete: bool = True  # False when a submodule is not checked out


def _ls_files(root: Path, *args: str) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z", *args], cwd=root, check=True, capture_output=True
    ).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def load_repo(root: Path) -> Repo:
    own = set(_ls_files(root, "--cached")) | set(
        _ls_files(root, "--others", "--exclude-standard")
    )
    files = sorted(p for p in own if (root / p).is_file())
    nested = sorted(set(_ls_files(root, "--cached", "--recurse-submodules")) - own)
    status = subprocess.run(
        ["git", "submodule", "status", "--recursive"],
        check=True,
        cwd=root,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    submodules = [line[1:].split()[1] for line in status if line.strip()]
    complete = not any(line.startswith("-") for line in status)
    return Repo(root, files, nested, submodules, complete)


def make_targets(repo: Repo) -> list[str]:
    """Every explicit and pattern target in every makefile of the repo."""
    targets: list[str] = []
    for rel in repo.files:
        if Path(rel).name.lower() not in (
            "makefile",
            "gnumakefile",
        ) and not rel.endswith(".mk"):
            continue
        for line in (
            (repo.root / rel).read_text(encoding="utf-8", errors="replace").splitlines()
        ):
            if line.startswith(("\t", "#", " ")):
                continue
            match = MAKE_RULE.match(line)
            if match:
                targets.extend(match[1].split())
    return targets


def make_targets_in(args: str) -> list[str]:
    """Every target in the words after `make`. A placeholder such as `opt-<name>` names no target."""
    # A placeholder such as <base branch> can hold a space. Quotes group the words of a value.
    args = re.sub(r"<[^>]*>", "<x>", args)
    try:
        words = shlex.split(args)
    except ValueError:
        words = args.split()
    found = []
    i = 0
    while i < len(words):
        word = words[i]
        if word in MAKE_VALUE_OPTIONS or (
            word == "-j" and i + 1 < len(words) and words[i + 1].isdigit()
        ):
            i += 2
            continue
        i += 1
        if word.startswith((">", "<", "2>")):
            break
        if word.startswith("-") or "=" in word:
            continue
        match = TARGET.match(word)
        if (
            match
            and word[match.end() : match.end() + 1] not in ("<", "*", "{", "$")
            and not match[0].endswith("-")
        ):
            found.append(match[0])
    return found


def shell_commands(line: str) -> list[str]:
    """Splits a shell line into commands at `&&`, `||`, `;` and `|`, and drops a `#` comment.

    Operators and `#` inside quotes are part of a value, not shell syntax.
    """
    commands, current, quote, i = [], "", "", 0
    while i < len(line):
        char = line[i]
        if char == "\\" and quote != "'":
            # A backslash keeps the next character, even a quote, as part of the value.
            current += line[i : i + 2]
            i += 2
            continue
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "#" and (not current or current[-1].isspace()):
            break
        elif line.startswith(("&&", "||"), i):
            commands.append(current)
            current, i = "", i + 2
            continue
        elif char in ";|":
            commands.append(current)
            current, i = "", i + 1
            continue
        current += char
        i += 1
    commands.append(current)
    return commands


def known_target(name: str, targets: list[str]) -> bool:
    return any(
        t == name or ("%" in t and fnmatch.fnmatchcase(name, t.replace("%", "*")))
        for t in targets
    )


def gitignore_entries(repo: Repo) -> list[str]:
    """Every .gitignore pattern, prefixed with its folder, with no slash at either end and no trailing /**."""
    entries = []
    for rel in repo.files:
        if Path(rel).name != ".gitignore":
            continue
        base = Path(rel).parent.as_posix()
        for line in (
            (repo.root / rel).read_text(encoding="utf-8", errors="replace").splitlines()
        ):
            line = line.strip()
            if not line or line.startswith(("#", "!")):
                continue
            line = line.removesuffix("/**").strip("/")
            entries.append(line if base == "." else f"{base}/{line}")
    return entries


def load_ignore(root: Path) -> tuple[list[str], list[str]]:
    """(path globs, doc globs) from .docs-check-ignore.

    A `doc:` line skips a whole Markdown file. A `make <glob>` line allows a make target.
    """
    path = root / IGNORE_FILE
    paths: list[str] = []
    docs: list[str] = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line.startswith("doc:"):
                docs.append(line.removeprefix("doc:").strip())
            elif line:
                paths.append(line.rstrip("/"))
    return paths, docs


class Index:
    """Answers whether a path that a doc names exists."""

    def __init__(self, repo: Repo):
        everything = repo.files + repo.nested
        self.paths = set(everything)
        for f in everything:
            parts = f.split("/")
            self.paths.update("/".join(parts[:i]) for i in range(1, len(parts)))
        self.top = {f.split("/", 1)[0] for f in repo.files}
        self.submodules = tuple(repo.submodules)
        self.complete = repo.complete
        self.ignored = gitignore_entries(repo)

    def exists(self, rel: str) -> bool:
        return rel.strip("/") in self.paths

    def tail_exists(self, tail: str) -> bool:
        """True if some path ends with `tail`. Docs often give a path from inside a package."""
        tail = tail.strip("/")
        return any(p == tail or p.endswith("/" + tail) for p in self.paths)

    def in_submodule(self, rel: str) -> bool:
        return any(rel == s or rel.startswith(s + "/") for s in self.submodules)

    def is_ignored(self, rel: str) -> bool:
        """True if git ignores the path, or a path that ends with it. Those are run outputs."""
        parts = rel.strip("/").split("/")
        heads = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
        return any(
            fnmatch.fnmatchcase(h, e)
            or fnmatch.fnmatchcase(h, "*/" + e)
            or e.endswith("/" + h)
            for e in self.ignored
            for h in heads
        )

    def suspicious(self, token: str) -> bool:
        """True if a path that was not found is likely dead, not a piece of a longer path.

        It is dead if it starts at a top-level entry of the repo, or if its first part
        names nothing in the repo (a renamed or removed folder). A bare folder name,
        such as `raw/`, is usually an output folder, so it is never suspicious.
        """
        stripped = RELATIVE_PREFIX.sub("", token)
        if stripped.endswith("/") and stripped.count("/") == 1:
            return False
        head = stripped.split("/", 1)[0]
        if head in self.top:
            return True
        # Without every submodule, a path into one cannot be told from a dead path.
        return self.complete and not self.tail_exists(head)


def resolve(doc: str, ref: str) -> str:
    """`ref` read from the folder of `doc`, as a repo-relative path. A leading / means the repo root."""
    if ref.startswith("/"):
        return ref.lstrip("/")
    parts: list[str] = []
    for part in (Path(doc).parent.as_posix() + "/" + ref).split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                return "../" + ref
            parts.pop()
        else:
            parts.append(part)
    return "/".join(parts)


def looks_like_path(token: str) -> bool:
    if "/" not in token or "://" in token or PLACEHOLDER.search(token):
        return False
    if token.startswith(("-", "~", "@", "/", ":")):
        return False
    return token.endswith("/") or token.lower().endswith(PATH_SUFFIXES)


def scan(
    doc: str, text: str, index: Index, targets: list[str]
) -> list[tuple[int, str, str]]:
    """Returns (line, kind, value) for each dead reference in one doc."""
    found: list[tuple[int, str, str]] = []
    in_fence = False
    opener = ""
    for number, line in enumerate(text.splitlines(), start=1):
        fence = FENCE.match(line)
        if fence and not in_fence:
            in_fence, opener = True, fence[1]
            continue
        # A fence closes only on its own marker, at least as long as the opener, with no
        # text after it. Any other fence line inside the block is content.
        if (
            fence
            and fence[1][0] == opener[0]
            and len(fence[1]) >= len(opener)
            and not fence[2].strip()
        ):
            in_fence = False
            continue
        spans = [line] if in_fence else [m[2] for m in INLINE_CODE.finditer(line)]
        for span in spans if targets else []:
            # A shell comment is prose: "# make sure ..." names no target.
            for command in shell_commands(span):
                match = MAKE_CALL.search(command)
                for name in make_targets_in(match[1]) if match else []:
                    if not known_target(name, targets):
                        found.append((number, "make", name))
        if in_fence:
            continue
        for match in LINK.finditer(INLINE_CODE.sub("", line)):
            ref = unquote(match[1].split("#", 1)[0].split("?", 1)[0])
            if not ref or SCHEME.match(ref):
                continue
            rel = resolve(doc, ref)
            if (
                not rel.startswith("../")
                and not index.exists(rel)
                and not index.in_submodule(rel)
            ):
                found.append((number, "link", ref))
        for span in spans:
            token = span.strip().rstrip(":,.")
            if not looks_like_path(token):
                continue
            relative = resolve(doc, token)
            rel = relative if token.startswith(("./", "../")) else token
            if rel.startswith("../") or index.exists(rel) or index.exists(relative):
                continue
            if (
                index.in_submodule(rel)
                or index.in_submodule(relative)
                or index.is_ignored(rel)
            ):
                continue
            if index.tail_exists(
                RELATIVE_PREFIX.sub("", token)
            ) or not index.suspicious(token):
                continue
            found.append((number, "path", rel))
    return found


def check(repo: Repo, exclude: list[str] | None = None) -> list[Problem]:
    index = Index(repo)
    targets = make_targets(repo)
    allowed, skipped = load_ignore(repo.root)
    skipped += exclude or []
    problems = []
    for doc in repo.files:
        if not doc.lower().endswith(".md") or any(
            fnmatch.fnmatchcase(doc, g) for g in skipped
        ):
            continue
        text = (repo.root / doc).read_text(encoding="utf-8", errors="replace")
        for number, kind, value in scan(doc, text, index, targets):
            key = f"make {value}" if kind == "make" else value.rstrip("/")
            if any(fnmatch.fnmatchcase(key, g) for g in allowed):
                continue
            if kind == "make":
                message = f"`make {value}`: no makefile in the repo has this target"
            elif kind == "link":
                message = f"link to `{value}`: no such file"
            else:
                message = f"`{value}`: no such file or folder"
            problems.append(Problem(doc, number, message))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="repo root (default: current directory)",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="skip Markdown files that match GLOB",
    )
    args = parser.parse_args(argv)
    repo = load_repo(args.root.resolve())
    if not repo.complete:
        print(
            "A submodule is not checked out. Paths into it are not checked.",
            file=sys.stderr,
        )
    problems = check(repo, args.exclude)
    for p in problems:
        print(f"::error file={p.path},line={p.line}::{p.message}")
    if problems:
        print(
            f"{len(problems)} dead reference(s) in the docs. Fix the doc, or add the path to "
            f"{IGNORE_FILE} with a reason if the doc names it on purpose."
        )
        return 1
    print("Docs check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
