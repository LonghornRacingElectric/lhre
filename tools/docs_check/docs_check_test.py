"""Pins what docs_check.py reports. Each test builds a small file tree in a temp dir, with no git."""

import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from tools.docs_check import docs_check


class DocsCheckTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.files: dict[str, str] = {}
        self.nested: list[str] = []
        self.submodules: list[str] = []
        self.complete = True
        self.write("makefile", "ci: lint test\nlint:\n\techo\nstandard-%:\n\techo\n")
        self.write("common/vehicle_io.py", "")
        self.write("docs/guide.md", "")

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.files[rel] = text

    def problems(self, doc_text, exclude=None):
        self.write("README.md", doc_text)
        repo = docs_check.Repo(
            self.root, sorted(self.files), self.nested, self.submodules, self.complete
        )
        return [
            (p.line, p.message)
            for p in docs_check.check(repo, exclude)
            if p.path == "README.md"
        ]

    def test_existing_references_pass(self):
        text = "\n".join(
            [
                "See [the guide](docs/guide.md#start) and `common/vehicle_io.py`.",
                "Run `make ci` or `make standard-eval-skidpad`.",
                "```bash",
                "make lint",
                "```",
            ]
        )
        self.assertEqual(self.problems(text), [])

    def test_dead_link(self):
        self.assertEqual(
            self.problems("[old](docs/gone.md)"),
            [(1, "link to `docs/gone.md`: no such file")],
        )

    def test_external_and_anchor_links_are_skipped(self):
        self.assertEqual(
            self.problems("[a](https://x.org/y.md) [b](#here) [c](mailto:a@b.c)"), []
        )

    def test_link_relative_to_the_doc(self):
        self.write("docs/other.md", "")
        self.write(
            "docs/index.md",
            "[ok](other.md) [up](../common/vehicle_io.py) [bad](missing.md)",
        )
        repo = docs_check.Repo(self.root, sorted(self.files), [], [])
        found = [(p.path, p.message) for p in docs_check.check(repo)]
        self.assertEqual(
            found, [("docs/index.md", "link to `missing.md`: no such file")]
        )

    def test_renamed_top_level_folder(self):
        # The case that left bobdyn.com describing a removed layout for two months.
        found = self.problems("Edit `_3_StandardSim/build_vehicle_sim.mos`.")
        self.assertEqual(
            found,
            [(1, "`_3_StandardSim/build_vehicle_sim.mos`: no such file or folder")],
        )

    def test_removed_file_under_existing_top_level_folder(self):
        found = self.problems("Use `common/old_helper.py`.")
        self.assertEqual(found, [(1, "`common/old_helper.py`: no such file or folder")])

    def test_path_given_from_inside_a_package(self):
        self.write("optimization/response/pipeline/generator.py", "")
        self.assertEqual(self.problems("See `pipeline/generator.py`."), [])

    def test_bare_output_folder_is_not_flagged(self):
        self.assertEqual(self.problems("Results land in `overlays/`."), [])

    def test_gitignored_output_is_not_flagged(self):
        self.write(".gitignore", "simulations/mbd/BuildBobLib/\nresults/**\n")
        self.assertEqual(
            self.problems("Delete `BuildBobLib/VehicleSim/` and `results/run1/x.csv`."),
            [],
        )

    def test_placeholders_and_patterns_are_skipped(self):
        text = "`studies/<name>/run.py` `out/*/x.yml` `a/{b,c}.py` `$HOME/x.py` `KEY=a/b.py`"
        self.assertEqual(self.problems(text), [])

    def test_absolute_container_path_is_skipped(self):
        self.assertEqual(self.problems("Docker sees `/workspace/vehicle.yml`."), [])

    def test_unknown_make_target(self):
        self.assertEqual(
            self.problems("Run `make regression`."),
            [(1, "`make regression`: no makefile in the repo has this target")],
        )

    def test_make_options_and_variables(self):
        self.write("simulation/Makefile", "test:\n\techo\n")
        self.assertEqual(
            self.problems(
                "`make -C simulation test` `make -j 4 lint` `make RUN= lint`"
            ),
            [],
        )

    def test_every_make_call_and_target_on_a_line(self):
        self.assertEqual(
            self.problems(
                "`make lint && make gone` `make lint other` `make ci > log.txt`"
            ),
            [
                (1, "`make gone`: no makefile in the repo has this target"),
                (1, "`make other`: no makefile in the repo has this target"),
            ],
        )

    def test_make_variable_values_are_not_targets(self):
        text = '`make lint BASE=origin/<base branch>` `make lint KNOBS="a.b c.d"`'
        self.assertEqual(self.problems(text), [])

    def test_make_target_families_are_skipped(self):
        self.assertEqual(self.problems("| `make envelope-*` | `make opt-<name>` |"), [])

    def test_make_in_prose_is_skipped(self):
        self.assertEqual(self.problems("Make sure you make regression baselines."), [])

    def test_shell_comments_in_fences_are_not_make_targets(self):
        text = "```bash\n# make sure the board is flashed\nmake lint  # make sure it passes\n```"
        self.assertEqual(self.problems(text), [])

    def test_unknown_make_target_in_fence(self):
        self.assertEqual(
            self.problems("```bash\n$ make regression\n```"),
            [(2, "`make regression`: no makefile in the repo has this target")],
        )

    def test_ignore_file_allows_a_make_target(self):
        self.write(".docs-check-ignore", "# defined in another repo\nmake regression\n")
        self.assertEqual(self.problems("Run `make regression`."), [])

    def test_no_makefile_means_no_make_check(self):
        del self.files["makefile"]
        self.assertEqual(self.problems("Run `make anything`."), [])

    def test_path_into_checked_out_submodule(self):
        self.submodules = ["engines/boblib"]
        self.nested = ["engines/boblib/BobLib/package.mo"]
        self.assertEqual(
            self.problems("`engines/boblib/BobLib/package.mo` and `BobLib/package.mo`"),
            [],
        )
        self.assertEqual(
            self.problems("`engines/boblib/BobLib/gone.mo`"), []
        )  # a path under a submodule root is the submodule's to check

    def test_missing_submodule_relaxes_unknown_folder_rule(self):
        self.submodules = ["engines/boblib"]
        self.complete = False
        self.assertEqual(self.problems("`BobLib/Experiments/VehicleSim.mo`"), [])
        # A path from a top-level folder of this repo is still checked.
        self.assertEqual(
            self.problems("`common/gone.py`"),
            [(1, "`common/gone.py`: no such file or folder")],
        )

    def test_dot_folder_path_is_checked_without_submodules(self):
        self.write(".github/workflows/ci.yml", "")
        self.submodules = ["engines/boblib"]
        self.complete = False
        self.assertEqual(
            self.problems(
                "`.github/workflows/ci.yml` `./common/vehicle_io.py` `../common/vehicle_io.py`"
            ),
            [],
        )
        self.assertEqual(
            self.problems("`.github/workflows/gone.yml`"),
            [(1, "`.github/workflows/gone.yml`: no such file or folder")],
        )

    def test_percent_encoded_link(self):
        self.write("docs/my doc.md", "")
        self.assertEqual(self.problems("[x](docs/my%20doc.md)"), [])

    def test_mixed_fences(self):
        text = "~~~text\n```\n~~~\n`gone/x.py`\n````md\n```\n````\n`common/gone.py`"
        self.assertEqual(
            self.problems(text),
            [
                (4, "`gone/x.py`: no such file or folder"),
                (8, "`common/gone.py`: no such file or folder"),
            ],
        )

    def test_fence_closer_takes_no_text(self):
        # "```md" inside a ``` block is content, so the block is still open.
        text = "```\n```md\n[x](docs/gone.md)\n```\n`gone/x.py`"
        self.assertEqual(
            self.problems(text), [(5, "`gone/x.py`: no such file or folder")]
        )

    def test_make_target_with_a_slash(self):
        self.write("makefile", "lint:\n\techo\nout/image.bin:\n\techo\n")
        self.assertEqual(self.problems("`make out/image.bin` and `make lint`"), [])
        self.assertEqual(
            self.problems("`make out/gone.bin`"),
            [(1, "`make out/gone.bin`: no makefile in the repo has this target")],
        )

    def test_quotes_hide_shell_syntax(self):
        text = '```sh\nmake lint NOTE=" # keep" && make gone\nmake lint KNOBS="a; make nope"\n```'
        self.assertEqual(
            self.problems(text),
            [(2, "`make gone`: no makefile in the repo has this target")],
        )

    def test_escaped_quotes_stay_in_the_value(self):
        text = '```sh\nmake lint NOTE="x\\" # keep" && make gone\nmake lint KNOBS="x\\"; make nope"\n```'
        self.assertEqual(
            self.problems(text),
            [(2, "`make gone`: no makefile in the repo has this target")],
        )

    def test_ls_files_splits_nul_output(self):
        done = subprocess.CompletedProcess([], 0, stdout=b"a.md\0dir/b c.py\0")
        with mock.patch.object(docs_check.subprocess, "run", return_value=done) as run:
            self.assertEqual(
                docs_check._ls_files(self.root, "--cached"), ["a.md", "dir/b c.py"]
            )
        self.assertEqual(run.call_args.args[0], ["git", "ls-files", "-z", "--cached"])

    def test_load_repo_finds_a_missing_submodule(self):
        def run(cmd, **_):
            if cmd[1] == "submodule":
                out = " abc123 sim/bobsim (v1)\n-def456 ext/lib\n"
                return subprocess.CompletedProcess(cmd, 0, stdout=out)
            if "--recurse-submodules" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=b"README.md\0sim/bobsim/x.py\0"
                )
            if "--cached" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=b"README.md\0sim/bobsim\0"
                )
            return subprocess.CompletedProcess(cmd, 0, stdout=b"")

        self.write("README.md", "")
        with mock.patch.object(docs_check.subprocess, "run", side_effect=run):
            repo = docs_check.load_repo(self.root)
        self.assertEqual(repo.files, ["README.md"])
        self.assertEqual(repo.nested, ["sim/bobsim/x.py"])
        self.assertEqual(repo.submodules, ["sim/bobsim", "ext/lib"])
        self.assertFalse(repo.complete)

    def test_main_exit_status(self):
        self.write("README.md", "[x](gone.md)")
        repo = docs_check.Repo(self.root, sorted(self.files), [], [], True)
        out = io.StringIO()
        with (
            mock.patch.object(docs_check, "load_repo", return_value=repo),
            redirect_stdout(out),
        ):
            self.assertEqual(docs_check.main(["--root", str(self.root)]), 1)
        self.assertIn(
            "::error file=README.md,line=1::link to `gone.md`", out.getvalue()
        )
        self.write("README.md", "[x](docs/guide.md)")
        with (
            mock.patch.object(docs_check, "load_repo", return_value=repo),
            redirect_stdout(out),
        ):
            self.assertEqual(docs_check.main(["--root", str(self.root)]), 0)

    def test_ignore_file(self):
        self.write(
            ".docs-check-ignore",
            "# old layout, named on purpose in a migration table\n_3_StandardSim/*\ndoc: CHANGELOG.md\n",
        )
        self.assertEqual(self.problems("`_3_StandardSim/x.py`"), [])
        self.write("CHANGELOG.md", "`gone/thing.py`")
        repo = docs_check.Repo(self.root, sorted(self.files), [], [])
        self.assertEqual([p.path for p in docs_check.check(repo)], [])

    def test_exclude_argument(self):
        self.assertEqual(self.problems("`gone/thing.py`", exclude=["README.md"]), [])

    def test_fenced_block_paths_are_not_checked(self):
        # Fences hold commands and output. Only make targets are checked there.
        self.assertEqual(self.problems("```\ncat gone/file.py\n```"), [])


if __name__ == "__main__":
    unittest.main()
