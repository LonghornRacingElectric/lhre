"""Pins what nav_hook.py puts in the docs nav and the index tables.

Each test builds a small repo tree in a temp dir. The last class reads the
real repo, so that a broken ADR or campaign fails here as well as in the
docs build.
"""

import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

from tools.docs import nav_hook

REPO = Path(__file__).resolve().parents[2]


def adr(number, title, status="Accepted", extra=""):
    return f"# ADR-{number}: {title}\n\n- **Status:** {status}\n- **Date:** 2026-12\n{extra}\n## Context\n\nText.\n"


def campaign(heading, question="Q?", status="Done", data="Upload pending", table=None):
    lines = ["---", "campaign:", f"  question: >-\n    {question}", f"  status: >-\n    {status}"]
    if data is not None:
        lines.append(f'  data: "{data}"')
    if table:
        lines.append(f"  table: {table}")
    return "\n".join(lines) + f"\n---\n# {heading}\n\nBody.\n"


class TreeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.write("docs/architecture/README.md", "# ADRs\n")
        self.write("autonomy/testing/README.md", "# Tests\n")
        self.write("autonomy/testing/tools/gate/README.md", "# Gate tools\n")

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel, text, newline="\n"):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline=newline)

    def assertFails(self, fn, *needles):
        with self.assertRaises(nav_hook.DocsError) as caught:
            fn()
        for needle in needles:
            self.assertIn(needle, str(caught.exception))


class AdrTest(TreeTest):
    def test_sorted_by_number_with_heading_titles(self):
        self.write("docs/architecture/037-merge-queue.md", adr("037", "PRs merge through GitHub's merge queue"))
        self.write("docs/architecture/002-bazel.md", adr("002", "Bazel with hermetic toolchains, not CMake"))
        self.write("docs/architecture/010-x.md", adr("010", "One `main`; always the current car", "Superseded by [ADR-037](037-merge-queue.md)"))
        self.assertEqual(
            nav_hook.nav_entries("adrs", self.root),
            [
                {"ADR-002 Bazel with hermetic toolchains, not CMake": "docs/architecture/002-bazel.md"},
                {"ADR-010 One main": "docs/architecture/010-x.md"},
                {"ADR-037 PRs merge through GitHub's merge queue": "docs/architecture/037-merge-queue.md"},
            ],
        )

    def test_status_is_first_sentence_of_a_wrapped_line(self):
        status = "Superseded (2026-10). The viewer moved into `viewer_tool`.\n  Kept for the history below."
        self.write("docs/architecture/013-viewer.md", adr("013", "A viewer", status))
        self.assertEqual(nav_hook.find_adrs(self.root)[0].status, "Superseded (2026-10)")

    def test_status_keeps_semicolon_clause_and_link(self):
        status = "Accepted; supersedes the rate-tier decision in [ADR-008](008-x.md)."
        self.write("docs/architecture/026-rates.md", adr("026", "Rates", status))
        self.assertEqual(
            nav_hook.find_adrs(self.root)[0].status,
            "Accepted; supersedes the rate-tier decision in [ADR-008](008-x.md)",
        )

    def test_crlf_files_parse(self):
        self.write("docs/architecture/001-monorepo.md", adr("001", "One monorepo"), newline="\r\n")
        self.assertEqual(nav_hook.find_adrs(self.root)[0].status, "Accepted")

    def test_duplicate_number_fails_and_names_both_files(self):
        self.write("docs/architecture/020-cpp-node-packages.md", adr("020", "C++ nodes"))
        self.write("docs/architecture/020-shared-dashboard.md", adr("020", "Dashboard"))
        self.write("docs/architecture/031-gateway.md", adr("031", "Gateway"))
        self.assertFails(
            lambda: nav_hook.find_adrs(self.root),
            "ADR-020 is used by 2 files",
            "020-cpp-node-packages.md",
            "020-shared-dashboard.md",
            "next free number (032)",
        )

    def test_heading_number_must_match_file_name(self):
        self.write("docs/architecture/033-sil.md", adr("032", "SIL"))
        self.assertFails(lambda: nav_hook.find_adrs(self.root), "033-sil.md", "ADR-032", "033")

    def test_heading_must_be_first_line(self):
        self.write("docs/architecture/005-x.md", "Intro.\n\n" + adr("005", "X"))
        self.assertFails(lambda: nav_hook.find_adrs(self.root), "first line must be `# ADR-005:")

    def test_status_line_is_required(self):
        self.write("docs/architecture/005-x.md", "# ADR-005: X\n\n- **Date:** 2026-12\n\n## Context\n\n- **Status:** late\n")
        self.assertFails(lambda: nav_hook.find_adrs(self.root), "005-x.md", "Status")

    def test_badly_named_file_fails(self):
        self.write("docs/architecture/38-new-thing.md", adr("038", "New"))
        self.assertFails(lambda: nav_hook.find_adrs(self.root), "38-new-thing.md", "NNN-short-slug.md")


class CampaignTest(TreeTest):
    def test_sorted_by_date_with_subpages_after_their_campaign(self):
        self.write("autonomy/testing/2026-12-08-bevo-cellular/README.md", campaign("BEVO cellular link on Orion, 2026-12-08"))
        self.write("autonomy/testing/2026-11-08-native-imu/README.md", campaign("Native Gazebo IMU fidelity"))
        self.write("autonomy/testing/2026-11-08-camera-mount-study/README.md", campaign("Stereo camera mount study, 2026-11-08"))
        self.write("autonomy/testing/2026-11-08-camera-mount-study/viewer/README.md", "# Camera-placement viewer\n")
        self.write("autonomy/testing/2026-11-08-camera-mount-study/log.md", "# Log\n")
        self.assertEqual(
            nav_hook.nav_entries("testing-campaigns", self.root),
            [
                {"Stereo camera mount study 2026-11-08": "autonomy/testing/2026-11-08-camera-mount-study/README.md"},
                {"Camera-placement viewer": "autonomy/testing/2026-11-08-camera-mount-study/viewer/README.md"},
                {"Native Gazebo IMU fidelity 2026-11-08": "autonomy/testing/2026-11-08-native-imu/README.md"},
                {"BEVO cellular link on Orion 2026-12-08": "autonomy/testing/2026-12-08-bevo-cellular/README.md"},
            ],
        )

    def test_missing_front_matter_fails(self):
        self.write("autonomy/testing/2026-12-09-x/README.md", "# X\n")
        self.assertFails(lambda: nav_hook.find_campaigns(self.root), "2026-12-09-x/README.md", "`campaign:` front matter")

    def test_main_table_needs_data(self):
        self.write("autonomy/testing/2026-12-09-x/README.md", campaign("X", data=None))
        self.assertFails(lambda: nav_hook.find_campaigns(self.root), "`campaign: data`")

    def test_simulator_table_needs_no_data(self):
        self.write("autonomy/testing/2026-12-09-x/README.md", campaign("X", data=None, table="simulator-validation"))
        self.assertEqual(nav_hook.find_campaigns(self.root)[0].data, "")

    def test_unknown_key_and_table_fail(self):
        self.write("autonomy/testing/2026-12-09-x/README.md", campaign("X", table="hardware"))
        self.assertFails(lambda: nav_hook.find_campaigns(self.root), "`table: hardware`")
        text = campaign("X").replace("campaign:\n", "campaign:\n  questoin: typo\n")
        self.write("autonomy/testing/2026-12-09-x/README.md", text)
        self.assertFails(lambda: nav_hook.find_campaigns(self.root), "questoin")

    def test_invalid_yaml_fails_with_the_path(self):
        self.write("autonomy/testing/2026-12-09-x/README.md", "---\ncampaign:\n  status: a: b\n---\n# X\n")
        self.assertFails(lambda: nav_hook.find_campaigns(self.root), "2026-12-09-x/README.md", "not valid YAML")

    def test_folder_without_readme_fails(self):
        (self.root / "autonomy/testing/2026-12-09-x").mkdir(parents=True)
        self.assertFails(lambda: nav_hook.find_campaigns(self.root), "2026-12-09-x/", "README.md")


class TitleTest(unittest.TestCase):
    def test_short_title(self):
        cases = {
            "Machine benchmark, 2026-11-16": "Machine benchmark",
            "FMU gate speed on hil (2026-12-02)": "FMU gate speed on hil",
            "safety_node C++ port: parity, gate, faults and timing (2026-12-04)": "safety_node C++ port",
            "Sim v2 gate, final, 2026-11-30": "Sim v2 gate, final",
            "One monorepo; `main` is always the current car": "One monorepo",
            "PR #133 integration validation": "PR #133 integration validation",
            "See [the plan](plan.md) now": "See the plan now",
        }
        for heading, title in cases.items():
            self.assertEqual(nav_hook.short_title(heading), title, heading)

    def test_first_heading_skips_code_fences(self):
        body = "```text\n# not a heading\n```\n\n# Real heading #\n"
        self.assertEqual(nav_hook.first_heading(body), "Real heading")


class NavTest(TreeTest):
    def setUp(self):
        super().setUp()
        self.write("docs/architecture/001-monorepo.md", adr("001", "One monorepo"))
        self.write("autonomy/testing/2026-10-04-a/README.md", campaign("A test, 2026-10-04"))

    def test_placeholders_expand_in_place(self):
        nav = yaml.safe_load(
            textwrap.dedent(
                """
                - Overview: README.md
                - Architecture:
                    - Overview: docs/architecture/README.md
                    - generated: adrs
                    - Testing: docs/testing.md
                - Autonomy:
                    - Testing:
                        - Overview: autonomy/testing/README.md
                        - generated: testing-campaigns
                        - Gate Tools: autonomy/testing/tools/gate/README.md
                """
            )
        )
        self.assertEqual(
            nav_hook.expand_nav(nav, self.root),
            [
                {"Overview": "README.md"},
                {
                    "Architecture": [
                        {"Overview": "docs/architecture/README.md"},
                        {"ADR-001 One monorepo": "docs/architecture/001-monorepo.md"},
                        {"Testing": "docs/testing.md"},
                    ]
                },
                {
                    "Autonomy": [
                        {
                            "Testing": [
                                {"Overview": "autonomy/testing/README.md"},
                                {"A test 2026-10-04": "autonomy/testing/2026-10-04-a/README.md"},
                                {"Gate Tools": "autonomy/testing/tools/gate/README.md"},
                            ]
                        }
                    ]
                },
            ],
        )

    def test_missing_placeholder_fails(self):
        nav = [{"generated": "adrs"}]
        self.assertFails(lambda: nav_hook.expand_nav(nav, self.root), "generated: testing-campaigns", "0 times")

    def test_repeated_placeholder_fails(self):
        nav = [{"generated": "adrs"}, {"generated": "adrs"}, {"generated": "testing-campaigns"}]
        self.assertFails(lambda: nav_hook.expand_nav(nav, self.root), "generated: adrs", "2 times")

    def test_unknown_placeholder_fails(self):
        nav = [{"generated": "plans"}]
        self.assertFails(lambda: nav_hook.expand_nav(nav, self.root), "unknown nav placeholder")


class IndexTest(TreeTest):
    ADR_PAGE = "# ADRs\n\n## Index\n\n<!-- generated: adr-index -->\nSee the site.\n<!-- end generated: adr-index -->\n\n## Format\n"

    def test_adr_table_replaces_the_block(self):
        self.write("docs/architecture/002-bazel.md", adr("002", "Bazel | not CMake"))
        self.write("docs/architecture/001-monorepo.md", adr("001", "One monorepo; `main` is current", "Superseded by [ADR-002](002-bazel.md). More."))
        out = nav_hook.render_indexes(self.ADR_PAGE, "docs/architecture/README.md", self.root)
        self.assertEqual(
            out,
            "# ADRs\n\n## Index\n\n"
            "| ADR | Decision | Status |\n| --- | -------- | ------ |\n"
            "| [001](001-monorepo.md) | One monorepo; `main` is current | Superseded by [ADR-002](002-bazel.md) |\n"
            "| [002](002-bazel.md) | Bazel \\| not CMake | Accepted |"
            "\n\n## Format\n",
        )

    def test_campaign_tables_split_by_table_key(self):
        self.write("autonomy/testing/2026-11-30-gate/README.md", campaign("Sim v2 gate, 2026-11-30", "Does it pass?", "Pass, 35 of 35", "[SharePoint](https://example.invalid/x)"))
        self.write("autonomy/testing/2026-11-19-hil/README.md", campaign("Extreme autocross on HIL, 2026-11-19", "How?", "Four of seven", None, "simulator-validation"))
        page = (
            "<!-- generated: campaign-index -->\nx\n<!-- end generated: campaign-index -->\n"
            "<!-- generated: simulator-validation-index -->\n<!-- end generated: simulator-validation-index -->\n"
        )
        out = nav_hook.render_indexes(page, "autonomy/testing/README.md", self.root)
        self.assertEqual(
            out,
            "| Campaign | Question | Status | Data |\n| -------- | -------- | ------ | ---- |\n"
            "| [2026-11-30 Sim v2 gate](2026-11-30-gate/README.md) | Does it pass? | Pass, 35 of 35 | [SharePoint](https://example.invalid/x) |\n"
            "| Campaign | Question | Status |\n| -------- | -------- | ------ |\n"
            "| [2026-11-19 Extreme autocross on HIL](2026-11-19-hil/README.md) | How? | Four of seven |\n",
        )

    def test_missing_marker_fails(self):
        self.assertFails(
            lambda: nav_hook.render_indexes("# ADRs\n", "docs/architecture/README.md", self.root),
            "<!-- generated: adr-index -->",
        )

    def test_other_pages_are_untouched(self):
        self.assertEqual(nav_hook.render_indexes("# Hi\n", "docs/testing.md", self.root), "# Hi\n")


class _Loader(yaml.SafeLoader):
    """Reads mkdocs.yml, whose `!!python/name:` tags name objects this test does not need."""


_Loader.add_multi_constructor("tag:yaml.org,2002:python/", lambda loader, suffix, node: None)


class RealRepoTest(unittest.TestCase):
    """The repo's own ADRs, campaigns, mkdocs.yml and index pages pass the hook's rules."""

    def test_nav_lists_every_adr_and_campaign(self):
        loader = _Loader((REPO / "mkdocs.yml").read_text(encoding="utf-8"))
        try:
            config = loader.get_single_data()
        finally:
            loader.dispose()
        self.assertIn("tools/docs/nav_hook.py", config["hooks"])
        paths = set()

        def walk(items):
            for item in items:
                for value in item.values() if isinstance(item, dict) else [item]:
                    if isinstance(value, list):
                        walk(value)
                    else:
                        paths.add(value)

        walk(nav_hook.expand_nav(config["nav"], REPO))
        adrs = {f"docs/architecture/{p.name}" for p in (REPO / "docs/architecture").glob("[0-9][0-9][0-9]-*.md")}
        campaigns = {
            f"autonomy/testing/{p.parent.name}/README.md"
            for p in (REPO / "autonomy/testing").glob("20[0-9][0-9]-*/README.md")
        }
        self.assertTrue(adrs and campaigns)
        self.assertLessEqual(adrs | campaigns, paths)

    def test_index_pages_render(self):
        for page in nav_hook.INDEXES:
            text = (REPO / page).read_text(encoding="utf-8")
            out = nav_hook.render_indexes(text, page, REPO)
            self.assertNotIn("<!-- generated:", out)


if __name__ == "__main__":
    unittest.main()
