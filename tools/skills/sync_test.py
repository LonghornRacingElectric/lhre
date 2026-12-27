"""Pins the skill stubs that sync.py writes and the drift that --check finds.
Each test builds a small file tree in a temp dir."""

import contextlib
import io
import shutil
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from tools.skills import sync

FRONTMATTER = "---\nname: {name}\ndescription: {description}\n---\n"


def stub(name, rel, description):
    return (
        FRONTMATTER.format(name=name, description=description)
        + f"\nRead `{rel}` in full, then follow it. That file is the skill.\n"
    )


class SyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.add_skill("docs/skills/write/SKILL.md", "write", "Write docs.")
        self.add_skill("sim/docs/skills/run-study/SKILL.md", "run-study", "Run a study.")

    def add_skill(self, rel, name, description, body="# Skill\n\nDo the task.\n", newline="\n"):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        text = FRONTMATTER.format(name=name, description=description) + "\n" + body
        path.write_bytes(text.replace("\n", newline).encode())

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sync.main(["--root", str(self.root), *args])
        return code, out.getvalue(), err.getvalue()

    def read(self, rel):
        return (self.root / rel).read_bytes().decode()

    def test_write_creates_both_stubs_with_exact_text(self):
        (self.root / "docs/skills/write/notes.md").write_text("not a skill\n")
        self.assertEqual(self.run_main()[0], 0)
        for stub_dir in sync.STUB_DIRS:
            self.assertEqual(
                self.read(f"{stub_dir}/write/SKILL.md"),
                stub("write", "docs/skills/write/SKILL.md", "Write docs."),
            )
            self.assertEqual(
                self.read(f"{stub_dir}/run-study/SKILL.md"),
                stub("run-study", "sim/docs/skills/run-study/SKILL.md", "Run a study."),
            )
        self.assertEqual(
            sorted(sync.present_stubs(self.root)),
            sorted(f"{d}/{n}/SKILL.md" for d in sync.STUB_DIRS for n in ("run-study", "write")),
        )

    def test_check_is_clean_after_sync(self):
        self.run_main()
        self.assertEqual(self.run_main("--check"), (0, "", ""))

    def test_check_reports_stale_description_and_writes_nothing(self):
        self.run_main()
        self.add_skill("docs/skills/write/SKILL.md", "write", "Write docs and comments.")
        before = self.read(".claude/skills/write/SKILL.md")
        code, out, _ = self.run_main("--check")
        self.assertEqual(code, 1)
        lines = out.splitlines()
        self.assertIn("::error file=.agents/skills/write/SKILL.md::stale stub: it differs from its SKILL.md", lines)
        self.assertIn("::error file=.claude/skills/write/SKILL.md::stale stub: it differs from its SKILL.md", lines)
        self.assertEqual(len(lines), 3)
        self.assertIn("`python3 tools/skills/sync.py`", lines[-1])
        self.assertEqual(self.read(".claude/skills/write/SKILL.md"), before)

    def test_check_reports_missing_and_extra_stubs(self):
        self.run_main()
        (self.root / ".agents/skills/write/SKILL.md").unlink()
        extra = self.root / ".claude/skills/old/SKILL.md"
        extra.parent.mkdir()
        extra.write_text("---\nname: old\n---\n")
        code, out, _ = self.run_main("--check")
        self.assertEqual(code, 1)
        self.assertEqual(
            out.splitlines()[:-1],
            [
                "::error file=.agents/skills/write/SKILL.md::missing stub",
                "::error file=.claude/skills/old/SKILL.md::extra file: no skill matches it",
            ],
        )
        self.assertFalse((self.root / ".agents/skills/write/SKILL.md").exists())
        self.assertTrue(extra.exists())

    def test_sync_removes_renamed_skill_and_stray_files(self):
        self.run_main()
        shutil.move(self.root / "sim/docs/skills/run-study", self.root / "sim/docs/skills/add-study")
        self.add_skill("sim/docs/skills/add-study/SKILL.md", "add-study", "Run a study.")
        (self.root / ".claude/skills/write/notes.md").write_text("stray\n")
        (self.root / ".agents/skills/README.md").write_text("stray\n")
        self.run_main()
        self.assertEqual(
            sorted(sync.present_stubs(self.root)),
            sorted(f"{d}/{n}/SKILL.md" for d in sync.STUB_DIRS for n in ("add-study", "write")),
        )
        for stub_dir in sync.STUB_DIRS:
            self.assertFalse((self.root / stub_dir / "run-study").exists())
            self.assertIn("sim/docs/skills/add-study/SKILL.md", self.read(f"{stub_dir}/add-study/SKILL.md"))
        self.assertEqual(self.run_main("--check")[0], 0)

    def test_sync_removes_stubs_of_deleted_skill(self):
        self.run_main()
        shutil.rmtree(self.root / "sim")
        self.run_main()
        for stub_dir in sync.STUB_DIRS:
            self.assertFalse((self.root / stub_dir / "run-study").exists())

    def assert_not_a_skill(self, rel):
        self.add_skill(rel, "hidden", "Not an lhre skill.")
        self.assertEqual(self.run_main()[0], 0)
        names = {Path(p).parent.name for p in sync.present_stubs(self.root)}
        self.assertEqual(names, {"write", "run-study"})

    def test_folder_with_no_skill_fails_and_deletes_nothing(self):
        self.run_main()
        for source in ("docs", "sim"):
            shutil.rmtree(self.root / source)
        before = sync.present_stubs(self.root)
        for args in ((), ("--check",)):
            code, _, err = self.run_main(*args)
            self.assertEqual(code, 1)
            self.assertIn("no docs/skills/<name>/SKILL.md", err)
        self.assertEqual(len(before), 4)
        self.assertEqual(sync.present_stubs(self.root), before)

    def test_default_root_is_the_repo_and_not_the_current_folder(self):
        wrong = self.root / "docs"
        roots = []
        with contextlib.chdir(wrong), unittest.mock.patch.object(sync, "sync", roots.append):
            self.assertEqual(sync.main([]), 0)
        self.assertEqual(roots, [Path(sync.__file__).resolve().parents[2]])

    def test_submodule_skill_gets_no_stub(self):
        (self.root / "sim/bobsim").mkdir(parents=True)
        (self.root / "sim/bobsim/.git").write_text("gitdir: ../../.git/modules/bobsim\n")
        self.assert_not_a_skill("sim/bobsim/docs/skills/hidden/SKILL.md")

    def test_node_modules_skill_gets_no_stub(self):
        self.assert_not_a_skill("app/node_modules/pkg/docs/skills/hidden/SKILL.md")

    def test_dot_folder_skill_gets_no_stub(self):
        # Claude Code keeps worktrees, which hold docs/skills, under .claude/.
        self.assert_not_a_skill(".claude/worktrees/wt/docs/skills/hidden/SKILL.md")

    def test_crlf_skill_writes_lf_and_crlf_stub_passes_check(self):
        self.add_skill("docs/skills/write/SKILL.md", "write", "Write docs.", newline="\r\n")
        self.run_main()
        expected = stub("write", "docs/skills/write/SKILL.md", "Write docs.")
        self.assertEqual(self.read(".claude/skills/write/SKILL.md"), expected)
        # A Windows checkout with core.autocrlf=true has CRLF stubs.
        for path in sync.present_stubs(self.root):
            data = (self.root / path).read_bytes()
            (self.root / path).write_bytes(data.replace(b"\n", b"\r\n"))
        self.assertEqual(self.run_main("--check"), (0, "", ""))

    def test_no_frontmatter_fails_and_writes_nothing(self):
        (self.root / "docs/skills/write/SKILL.md").write_text("# Write\n\nNo frontmatter.\n")
        for args in ((), ("--check",)):
            with self.subTest(args=args):
                code, out, err = self.run_main(*args)
                self.assertEqual(code, 1)
                self.assertIn("docs/skills/write/SKILL.md: no frontmatter", err)
                self.assertFalse((self.root / ".claude").exists())

    def test_unclosed_frontmatter_fails(self):
        (self.root / "docs/skills/write/SKILL.md").write_text("---\nname: write\n\nBody.\n")
        self.assertIn("no frontmatter", self.run_main()[2])

    def assert_rejected(self, rel, message):
        for args in ((), ("--check",)):
            with self.subTest(args=args):
                code, _, err = self.run_main(*args)
                self.assertEqual(code, 1)
                self.assertIn(f"{rel}: {message}", err)
                self.assertFalse((self.root / ".claude").exists())

    def test_name_must_match_folder(self):
        self.add_skill("docs/skills/write/SKILL.md", "writer", "Write docs.")
        self.assert_rejected("docs/skills/write/SKILL.md", "name 'writer' must match the folder name 'write'")

    def test_missing_name_fails(self):
        (self.root / "docs/skills/write/SKILL.md").write_text("---\ndescription: Write docs.\n---\n")
        self.assert_rejected("docs/skills/write/SKILL.md", "name '' must match")

    def test_name_breaking_the_spec_fails(self):
        for name in ("Plan", "plan_docs", "plan--docs", "-plan", "plan-", "p" * 65):
            with self.subTest(name=name):
                rel = f"docs/skills/{name}/SKILL.md"
                self.add_skill(rel, name, "Make a plan.")
                code, _, err = self.run_main("--check")
                self.assertEqual(code, 1)
                self.assertIn(f"{rel}: name '{name}' must have 64 characters or fewer", err)
                shutil.rmtree(self.root / f"docs/skills/{name}")

    def test_longest_name_passes(self):
        name = "p" * 31 + "-" + "p" * 32
        self.add_skill(f"docs/skills/{name}/SKILL.md", name, "Make a plan.")
        self.assertEqual(self.run_main()[0], 0)

    def test_missing_or_empty_description_fails(self):
        for frontmatter in ("name: write", "name: write\ndescription:", 'name: write\ndescription: ""'):
            with self.subTest(frontmatter=frontmatter):
                (self.root / "docs/skills/write/SKILL.md").write_text(f"---\n{frontmatter}\n---\n")
                self.assert_rejected("docs/skills/write/SKILL.md", "no description")

    def test_description_limit_is_1024_characters(self):
        self.add_skill("docs/skills/write/SKILL.md", "write", "w" * 1024)
        self.assertEqual(self.run_main()[0], 0)
        shutil.rmtree(self.root / ".claude")
        shutil.rmtree(self.root / ".agents")
        self.add_skill("docs/skills/write/SKILL.md", "write", "w" * 1025)
        self.assert_rejected("docs/skills/write/SKILL.md", "description has 1025 characters. The limit is 1024.")

    def test_folded_description_counts_every_line(self):
        lines = ["name: write", "description: >-", "  " + "w" * 600, "  " + "w" * 600, "license: MIT"]
        (self.root / "docs/skills/write/SKILL.md").write_text("---\n" + "\n".join(lines) + "\n---\n")
        self.assert_rejected("docs/skills/write/SKILL.md", "description has 1201 characters")

    def test_duplicate_names_fail(self):
        self.add_skill("apps/docs/skills/write/SKILL.md", "write", "Write app docs.")
        code, _, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("skill name 'write'", err)
        self.assertIn("apps/docs/skills/write/SKILL.md", err)
        self.assertIn("docs/skills/write/SKILL.md", err)
        self.assertFalse((self.root / ".claude").exists())


if __name__ == "__main__":
    unittest.main()
