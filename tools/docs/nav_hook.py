"""MkDocs hook that generates the ADR list and the autonomy testing campaign list.

Two lists in the docs grow by one entry in many PRs: the Architecture
Decision Records (ADRs, `docs/architecture/NNN-*.md`) and the autonomy
testing campaigns (`autonomy/testing/<YYYY-MM-DD>-<name>/README.md`). When
each PR added its entry by hand to the `nav` in `mkdocs.yml` and to an
index table, two open PRs always conflicted at the same line. This hook
makes both lists from the files on disk at docs build time, so a new ADR
or campaign touches only its own files.

Nav: `mkdocs.yml` holds one placeholder entry for each list, for example
`- generated: adrs`. The hook replaces each placeholder with one entry for
each page, in sorted order.

The hook does this in `on_config`, not in `on_nav`. In `on_config` the nav
is still plain YAML data (lists, dicts and strings). The hook puts plain
entries in place of the placeholder, and MkDocs then builds and checks the
nav as if a person wrote the entries: it finds each file, and `--strict`
fails on an entry with no file. `on_nav` gets built `Navigation` objects.
Pages added there need hand-made `Page` and `Section` objects with parent
and previous/next links, and they skip MkDocs's own nav checks.

Index tables: `docs/architecture/README.md` and `autonomy/testing/README.md`
hold marker comments. In `on_page_markdown` the hook replaces the text
between `<!-- generated: NAME -->` and `<!-- end generated: NAME -->` with
the table. On GitHub the reader sees the text between the markers, which
links to the published table.

Sources of each field:

- ADR: the number comes from the file name. The title comes from the first
  line, `# ADR-NNN: Title`. The status is the first sentence of the
  `- **Status:** ...` line.
- Campaign: the date comes from the folder name and the title from the
  first `#` heading. The question, status and data link cannot be read
  reliably from the README text, so each campaign README starts with a
  `campaign:` front matter block. `autonomy/testing/README.md` documents
  it.

The hook fails the build when two ADRs share a number, when a page breaks
the format above, or when a placeholder or a marker is missing.

MkDocs loads a hook file on its own, with no package around it, so this
module imports nothing from the repo. It needs only the standard library
and PyYAML, which MkDocs itself needs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

ADR_DIR = "docs/architecture"
ADR_README = f"{ADR_DIR}/README.md"
CAMPAIGN_DIR = "autonomy/testing"
CAMPAIGN_README = f"{CAMPAIGN_DIR}/README.md"

# The key of a placeholder entry in the mkdocs.yml nav: `- generated: <list>`.
PLACEHOLDER_KEY = "generated"
NAV_LISTS = ("adrs", "testing-campaigns")

ADR_FILE = re.compile(r"^(\d{3})-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
ADR_HEADING = re.compile(r"^# ADR-(\d{3}): (\S.*?)\s*$")
ADR_STATUS = re.compile(r"^- \*\*Status:\*\*\s*(\S.*)$")
CAMPAIGN_FOLDER = re.compile(r"^(\d{4}-\d{2}-\d{2})-[a-z0-9]+(?:-[a-z0-9]+)*$")
HEADING = re.compile(r"^#[ \t]+(\S.*?)[ \t#]*$")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
FRONT_MATTER = re.compile(r"\A---[ \t]*\n(.*?\n)?(?:---|\.\.\.)[ \t]*(?:\n|\Z)", re.S)
# A trailing date in a heading, as in "Machine benchmark, 2026-11-16" or "(2026-12-02)".
TRAILING_DATE = re.compile(r"[\s,]*\(?\d{4}-\d{2}-\d{2}\)?\s*$")
# A sentence ends at a period, a space and a capital letter.
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")

CAMPAIGN_KEYS = {"question", "status", "data", "table"}
MAIN_TABLE = "main"
SIMULATOR_TABLE = "simulator-validation"
CAMPAIGN_TABLES = (MAIN_TABLE, SIMULATOR_TABLE)


class DocsError(Exception):
    """A page or mkdocs.yml breaks a rule this hook needs. The message says how to fix it."""


@dataclass(frozen=True)
class Adr:
    number: str  # three digits, as in the file name
    path: str  # repo-relative, with forward slashes
    title: str  # the heading after "ADR-NNN: "
    status: str  # first sentence of the Status line

    @property
    def nav_title(self) -> str:
        return f"ADR-{self.number} {short_title(self.title)}"


@dataclass(frozen=True)
class Campaign:
    date: str
    folder: str  # repo-relative folder
    title: str  # the first heading, shortened, with no date
    question: str
    status: str
    data: str
    table: str
    subpages: tuple[tuple[str, str], ...]  # (title, path) of READMEs in subfolders

    @property
    def path(self) -> str:
        return f"{self.folder}/README.md"

    @property
    def nav_title(self) -> str:
        return f"{self.title} {self.date}"


def short_title(heading: str) -> str:
    """A nav title from a heading: plain text, cut at the first colon or semicolon, with no date."""
    text = MARKDOWN_LINK.sub(r"\1", heading).replace("`", "")
    text = TRAILING_DATE.sub("", text)
    text = re.split(r"[:;]", text, maxsplit=1)[0]
    return TRAILING_DATE.sub("", text).strip(" ,.")


def first_sentence(text: str) -> str:
    """The first sentence, with no final period, so that a table cell reads like a label."""
    sentence = SENTENCE_END.split(text.strip(), maxsplit=1)[0]
    return sentence[:-1] if sentence.endswith(".") else sentence


def split_front_matter(text: str, path: str) -> tuple[dict, str]:
    """(front matter, body) of a Markdown file. No front matter gives an empty dict."""
    text = text.replace("\r\n", "\n")
    match = FRONT_MATTER.match(text)
    if not match:
        return {}, text
    try:
        meta = yaml.safe_load(match[1] or "") or {}
    except yaml.YAMLError as err:
        raise DocsError(f"{path}: the front matter is not valid YAML: {err}") from err
    if not isinstance(meta, dict):
        raise DocsError(f"{path}: the front matter must be a YAML mapping.")
    return meta, text[match.end() :]


def first_heading(body: str) -> str | None:
    """The text of the first `# ` heading outside code fences."""
    fence = ""
    for line in body.splitlines():
        marker = FENCE.match(line)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1][0] == fence[0] and len(marker[1]) >= len(fence):
                fence = ""
            continue
        if not fence:
            heading = HEADING.match(line)
            if heading:
                return heading[1]
    return None


def read_adr(root: Path, name: str) -> Adr:
    path = f"{ADR_DIR}/{name}"
    number = ADR_FILE.match(name)[1]
    _, body = split_front_matter((root / path).read_text(encoding="utf-8"), path)
    lines = body.splitlines()
    heading = ADR_HEADING.match(lines[0]) if lines else None
    if not heading:
        raise DocsError(
            f"{path}: the first line must be `# ADR-{number}: <decision>`. "
            f"See {ADR_README}#format."
        )
    if heading[1] != number:
        raise DocsError(
            f"{path}: the heading says ADR-{heading[1]}, but the file name says "
            f"{number}. Make them the same."
        )
    status = None
    for i, line in enumerate(lines[1:], start=1):
        if line.startswith("## "):
            break
        match = ADR_STATUS.match(line)
        if match:
            # A list item can wrap onto indented lines.
            parts = [match[1]]
            for more in lines[i + 1 :]:
                if not more.startswith("  ") or not more.strip():
                    break
                parts.append(more.strip())
            status = " ".join(parts)
            break
    if status is None:
        raise DocsError(
            f"{path}: no `- **Status:** ...` line before the first `## ` section. "
            f"See {ADR_README}#format."
        )
    return Adr(number, path, heading[2], first_sentence(status))


def find_adrs(root: Path) -> list[Adr]:
    """Every ADR, sorted by number. Fails on a shared number or a badly named file."""
    folder = root / ADR_DIR
    by_number: dict[str, list[str]] = {}
    for entry in sorted(folder.iterdir()):
        if not entry.is_file() or entry.suffix != ".md" or entry.name == "README.md":
            continue
        match = ADR_FILE.match(entry.name)
        if not match:
            raise DocsError(
                f"{ADR_DIR}/{entry.name}: an ADR file name must be `NNN-short-slug.md`, "
                f"with three digits and lowercase words. See {ADR_README}#format."
            )
        by_number.setdefault(match[1], []).append(entry.name)
    shared = {n: names for n, names in by_number.items() if len(names) > 1}
    if shared:
        free = f"{max(int(n) for n in by_number) + 1:03d}"
        lines = [
            f"ADR-{n} is used by {len(names)} files: {', '.join(names)}."
            for n, names in sorted(shared.items())
        ]
        raise DocsError(
            " ".join(lines) + f" Each ADR needs its own number. Give the newer "
            f"ADR the next free number ({free}): rename its file and its heading."
        )
    return [read_adr(root, names[0]) for _, names in sorted(by_number.items())]


def read_campaign(root: Path, name: str, date: str) -> Campaign:
    folder = f"{CAMPAIGN_DIR}/{name}"
    path = f"{folder}/README.md"
    if not (root / path).is_file():
        raise DocsError(f"{folder}/: a campaign folder needs a README.md.")
    meta, body = split_front_matter((root / path).read_text(encoding="utf-8"), path)
    heading = first_heading(body)
    if not heading:
        raise DocsError(f"{path}: no `# ` heading. The nav title comes from it.")
    fields = meta.get("campaign")
    how = f"See {CAMPAIGN_README}#index-fields."
    if not isinstance(fields, dict):
        raise DocsError(
            f"{path}: no `campaign:` front matter. The campaign index reads the "
            f"question, status and data link from it. {how}"
        )
    unknown = sorted(set(fields) - CAMPAIGN_KEYS)
    if unknown:
        raise DocsError(f"{path}: unknown `campaign:` keys {unknown}. {how}")
    table = fields.get("table", MAIN_TABLE)
    if table not in CAMPAIGN_TABLES:
        raise DocsError(
            f"{path}: `table: {table}` is not one of {', '.join(CAMPAIGN_TABLES)}. {how}"
        )
    required = ["question", "status"] + (["data"] if table == MAIN_TABLE else [])
    values = {}
    for key in ("question", "status", "data"):
        value = fields.get(key, "")
        if not isinstance(value, str) or (key in required and not value.strip()):
            raise DocsError(f"{path}: `campaign: {key}` must be a non-empty string. {how}")
        values[key] = " ".join(value.split())
    subpages = []
    for readme in sorted((root / folder).rglob("README.md")):
        rel = readme.relative_to(root).as_posix()
        if rel == path:
            continue
        _, sub_body = split_front_matter(readme.read_text(encoding="utf-8"), rel)
        sub_heading = first_heading(sub_body)
        if not sub_heading:
            raise DocsError(f"{rel}: no `# ` heading. The nav title comes from it.")
        subpages.append((short_title(sub_heading), rel))
    return Campaign(
        date=date,
        folder=folder,
        title=short_title(heading),
        question=values["question"],
        status=values["status"],
        data=values["data"],
        table=table,
        subpages=tuple(subpages),
    )


def find_campaigns(root: Path) -> list[Campaign]:
    """Every campaign folder, oldest first. Other folders, such as tools/, are not campaigns."""
    campaigns = []
    for entry in sorted((root / CAMPAIGN_DIR).iterdir()):
        match = CAMPAIGN_FOLDER.match(entry.name)
        if entry.is_dir() and match:
            campaigns.append(read_campaign(root, entry.name, match[1]))
    return campaigns


def nav_entries(name: str, root: Path) -> list[dict[str, str]]:
    if name == "adrs":
        return [{adr.nav_title: adr.path} for adr in find_adrs(root)]
    entries = []
    for campaign in find_campaigns(root):
        entries.append({campaign.nav_title: campaign.path})
        entries.extend({title: path} for title, path in campaign.subpages)
    return entries


def expand_nav(nav: list, root: Path) -> list:
    """A copy of the mkdocs.yml nav with each placeholder replaced by its list."""
    seen: list[str] = []

    def expand(items: list) -> list:
        out = []
        for item in items:
            if isinstance(item, dict) and set(item) == {PLACEHOLDER_KEY}:
                name = item[PLACEHOLDER_KEY]
                if name not in NAV_LISTS:
                    raise DocsError(
                        f"mkdocs.yml: unknown nav placeholder `{PLACEHOLDER_KEY}: {name}`. "
                        f"Known lists: {', '.join(NAV_LISTS)}."
                    )
                seen.append(name)
                out.extend(nav_entries(name, root))
            elif isinstance(item, dict):
                out.append(
                    {k: expand(v) if isinstance(v, list) else v for k, v in item.items()}
                )
            else:
                out.append(item)
        return out

    expanded = expand(nav)
    for name in NAV_LISTS:
        count = seen.count(name)
        if count != 1:
            raise DocsError(
                f"mkdocs.yml: the nav must hold `- {PLACEHOLDER_KEY}: {name}` once, "
                f"not {count} times. tools/docs/nav_hook.py puts the list there."
            )
    return expanded


def cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def adr_table(adrs: list[Adr]) -> str:
    rows = ["| ADR | Decision | Status |", "| --- | -------- | ------ |"]
    for adr in adrs:
        name = adr.path.rsplit("/", 1)[1]
        rows.append(f"| [{adr.number}]({name}) | {cell(adr.title)} | {cell(adr.status)} |")
    return "\n".join(rows)


def campaign_table(campaigns: list[Campaign], table: str) -> str:
    chosen = [c for c in campaigns if c.table == table]
    if table == MAIN_TABLE:
        rows = ["| Campaign | Question | Status | Data |", "| -------- | -------- | ------ | ---- |"]
    else:
        rows = ["| Campaign | Question | Status |", "| -------- | -------- | ------ |"]
    for c in chosen:
        link = f"[{c.date} {cell(c.title)}]({c.folder.rsplit('/', 1)[1]}/README.md)"
        row = f"| {link} | {cell(c.question)} | {cell(c.status)} |"
        if table == MAIN_TABLE:
            row += f" {cell(c.data)} |"
        rows.append(row)
    return "\n".join(rows)


# Page -> {marker name: function of the repo root that renders the table}.
INDEXES = {
    ADR_README: {"adr-index": lambda root: adr_table(find_adrs(root))},
    CAMPAIGN_README: {
        "campaign-index": lambda root: campaign_table(find_campaigns(root), MAIN_TABLE),
        "simulator-validation-index": lambda root: campaign_table(
            find_campaigns(root), SIMULATOR_TABLE
        ),
    },
}


def render_indexes(markdown: str, page: str, root: Path) -> str:
    """The page's Markdown with each generated block replaced by its table."""
    for name, render in INDEXES.get(page, {}).items():
        block = re.compile(
            rf"<!-- generated: {re.escape(name)} -->.*?<!-- end generated: {re.escape(name)} -->",
            re.S,
        )
        found = list(block.finditer(markdown))
        if len(found) != 1:
            raise DocsError(
                f"{page}: needs one `<!-- generated: {name} -->` ... "
                f"`<!-- end generated: {name} -->` block. tools/docs/nav_hook.py puts "
                f"the table there."
            )
        start, end = found[0].span()
        markdown = markdown[:start] + render(root) + markdown[end:]
    return markdown


def _root(config) -> Path:
    return Path(config.config_file_path).resolve().parent


def on_config(config):
    """Puts the generated lists in place of the nav placeholders."""
    from mkdocs.exceptions import PluginError

    try:
        config["nav"] = expand_nav(config["nav"] or [], _root(config))
    except DocsError as err:
        raise PluginError(str(err)) from err
    return config


def on_page_markdown(markdown, page, config, files):
    """Puts the generated index tables in the two index pages."""
    from mkdocs.exceptions import PluginError

    try:
        return render_indexes(markdown, page.file.src_uri, _root(config))
    except DocsError as err:
        raise PluginError(str(err)) from err
