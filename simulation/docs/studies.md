# Studies

A study is a record, like an ADR. It asks one engineering question about the
current car and gives the answer, the date, and the car, BobSim and BobLib
versions that it ran on. The folder holds only the newest record. A rerun
overwrites it, and git history holds the old ones
([ADR-048](../../docs/architecture/048-study-records.md)).

```text
studies/<name>/
  README.md        # the record. The question is its title
  study.yml        # the question, the rule, the assumptions and the sweep
  run.py           # reads study.yml, checks itself and writes to OUT_DIR
  provenance.json  # what the record ran on, written by make study
```

```bash
make new-study S=<name>   # copy the template
make study S=<name>       # run it, update the record, say if the answer changed
make stale S=<name>       # show what changed since the run
```

A person can ask an agent to "update the `<name>` study". The
[study skill](skills/study/SKILL.md) does the rest.

## What a good study is

The numbers in a study are easy to replace. The question and the way that
you decide are worth your time. The test of a study is this: a new agent can
rerun it from one prompt, with no questions, and reach the same answer.

1. **One question.** "Which Ackermann is best for the 2027 car?", not "explore
   steering". The question is the title. A second question is a second study.
2. **A decision that waits for it.** `decision` in `study.yml` names the
   choice, and what must be settled before that choice.
3. **Settled inputs.** An answer is only as firm as its least settled input.
   See [Can it decide?](#can-it-decide).
4. **A rule from before the run.** `rule` in `study.yml` says which result
   gives each answer, and how big a difference counts. `run.py` applies it.
   Then a rerun can say "same answer" or "it flipped". Do not change the rule
   after you see a result.
5. **No copied car numbers.** Each one comes from the vehicle file, or is an
   assumption in `study.yml` with its source.
6. **Checks that stop the run.** At least a sign, a unit and one case with a
   known result. An easy rerun also makes a wrong answer easy to publish.
7. **A short script.** It calls BobSim. It does not build BobSim again. Code
   that a second study needs moves to `tools/`.
8. **One doc.** `README.md` is the whole record. It gives the answer first,
   then why, then how sure you are. Keep what a reader needs to use or doubt
   the answer. The rest stays in `out/`, and a rerun makes it again.

CI checks the parts that a machine can see
([the study gate](tests.md#the-study-gate)). It cannot see if the
question matters, if the inputs are ready, if the rule is fair, if the checks
are strong or if the physics is right. A reviewer reads for those.

## Can it decide?

Before the first run, list the inputs that can move the answer. Give each
assumption in `study.yml` one of these words as its `status`:

| Status | Meaning |
| ------ | ------- |
| `frozen` | Measured on this car, or fixed by a design that no longer changes. |
| `provisional` | The best value today. It can still move. |
| `placeholder` | Not a value for this car, such as a guess or a part from an old car. |

Values in the car file count too. The current design can still change them.

Then change each input that is not frozen over the range that it can take.

- If no such change flips the answer, the study can decide.
- If one flips it, the study is a screening result. It can say what matters.
  It cannot pick a part or a number.
- If you know that before the run, stop. The useful answer is what to settle
  first, and you do not need a study for it.

**Can it decide?** in the record says which one it is, near the top, and
names the inputs that are not settled.

A study that sets a target must not need the design that the target decides.
For example, an Ackermann, anti-dive or anti-squat study gives the hardpoints
a target. Its inputs are the tire, mass, CG, wheelbase, track, roll stiffness
split, brake bias and differential. "Do these hardpoints meet the target?" is
a second study.

## Versions

A record is true for the versions that it names, and for no others. A BobSim,
BobLib or vehicle change never fails CI because of a study, and does not ask
for a rerun. Nobody gets a message when a change moves an old answer. So
before you use an answer, read its versions or run `make stale S=<name>`.

When someone needs the answer again, update the study. If the answer is the
same, the update needs only a light review. If the answer changed, a person
reads the result before it merges.

## study.yml

| Key | Value |
| --- | ----- |
| `question` | The question in one sentence. It is the title of the record. |
| `decision` | The choice that the answer informs, and what must be settled before it. |
| `rule` | Which result gives each answer, and the smallest difference that counts. |
| `assumptions` | Each number that is not in the vehicle file, as `{value, status, source}`. |
| `parameters` | The fixed study choices of each case. |
| `sweep` | A list of values for each swept parameter. |

- Add keys when the study needs them, such as the limits that the rule uses.
- When the vehicle file gains a number that a study assumes, delete the
  assumption and read the vehicle file. A study with no assumption needs no
  `assumptions` key.
- `status` says how settled the number is ([Can it decide?](#can-it-decide)).
  `run.py` reads `value`.

## run.py

`make study S=<name>` runs `run.py` in the container from `simulation/`.
The script gets these environment variables:

| Variable | Value |
| -------- | ----- |
| `BOBSIM_VEHICLE` | `/lhre/vehicle/vehicle.yml`. A variant on a [private tire](../../vehicle/private/README.md) gets a copy of it |
| `OUT_DIR` | `out/.staging/<name>`. It exists before `run.py` starts. |
| `STUDY` | `<name>` |
| `STUDY_VARIANT` | The variant name `V`. Empty for the main run. |
| `LHRE_SHA`, `BOBSIM_SHA`, `BOBLIB_SHA` | The commits as the host sees them |
| `STUDY_WORKERS` | CPU limit for parallel cases. Empty means all CPUs. |

- Read the inputs from `study.yml`, and the car from `BOBSIM_VEHICLE`.
- Take unit constants from `scipy.constants`, such as `g`, `lb` and `inch`.
- Write every output to `OUT_DIR`. Write nothing else.
- Write `summary.json` with every result and the inputs that the run used.
- Write `readme.json` with `question`, `answer`, `checks` and each other
  value that the record shows. `answer` is a short choice in words, such as
  "pro" or "too close to call". Keep measured numbers out of it, because each
  rerun moves them a little and the answer would seem to change.
- To test a parameter change, load the vehicle, change the value in memory
  or in a copy under `OUT_DIR`, and pass that to BobSim.
- Import public BobSim modules. Do not copy or change BobSim. See the
  [bobsim-boundary skill](skills/bobsim-boundary/SKILL.md).
- Do not import another study.

If `run.py` fails, the record and `out/<name>/` keep the last good result.
The failed run stays in `out/.staging/<name>/`.

## Variants

A variant runs the same study with changed inputs, for example a higher
tire grip scale. Put the changed inputs in a second config file next to
`study.yml`. The template `run.py` reads it with `--config`:

```bash
make study S=<name> ARGS="--config studies/<name>/mu075.yml" V=mu075
```

- `ARGS` goes to `run.py`. `V` names the variant and is required with
  `ARGS`.
- The outputs go to `out/<name>--<V>/`. The README does not change.
- To compare, put the variant next to the main run: the same tables and
  values, for example `readme.json`, are in both folders.
- If a variant changes the answer, say so in the README, and keep the
  README run at the nominal inputs.

## Parallel cases

A study that solves many independent cases can run them in parallel.
`tools/parallel.py` gives `map_cases(fn, cases)`:

```python
from tools.parallel import map_cases

def solve(case):
    ...
    return rows

if __name__ == "__main__":
    results = map_cases(solve, cases)
```

- `map_cases` runs `fn` on each case in a separate process. It returns the
  results in the same order as `cases`, so the output does not change with
  the CPU count.
- `fn` must be a top-level function. Each case and each result must pickle.
  A lambda does not pickle. Use a small class with `__call__` instead.
- Put everything a case needs into the case. Do not rely on globals that
  `main()` sets.
- Write files only in the parent process. Workers return data.
- `make study S=<name> STUDY_WORKERS=1` runs the cases one at a time. Use it
  to debug.
- The container gets the CPUs that Docker Desktop allows. Change that in
  Docker Desktop under Settings, Resources.

## README.md

The template has the layout: the question, the record lines, **Why** and
**How sure**.
Write for a team member who did not run the study, in
[Simplified Technical English](../AGENTS.md#writing). Give each number its
unit.

### Numbers from the run

`make study` fills `README.md` from the run, so no number is typed by hand. Put a marker around each value. The markers are HTML
comments, so the published page shows only the value.

| Marker | Fills in |
| ------ | -------- |
| `<!-- out:table.md -->` … `<!-- /out -->` | A Markdown file from `OUT_DIR`, as is. |
| `<!-- out:summary.json#a/b/c\|+.1f -->` … `<!-- /out -->` | One value from a JSON file. `/` separates keys. The text after `\|` is a Python format spec. |

- Put a block marker on its own line. Put a value marker inside a sentence.
  Do not put a marker that has `|` in a table.
- `make study` also copies `provenance.json`, and each figure that it
  links, from `out/<name>/` to the study folder. Commit at most two small
  figures.
- A marker that names a missing file or key stops `make study`. A value
  that is `null` or NaN also stops it. Fix the marker or `run.py`.
- Words stay yours. Read the new numbers after each run, and change the
  text if it is no longer true.

## Provenance

`make study` writes `provenance.json` before `run.py` starts. If `run.py`
succeeds, `make study` copies it to the study folder.

The schema is `lhre.provenance.v2`. The file records:

- The study, the variant and the arguments of `run.py` (`argv`).
- The lhre, BobSim and BobLib commits and their dirty state. BobLib also
  has `gitlink`, the commit that the BobSim pin names.
- The image ID and the Python version.
- The vehicle path and SHA-256, the bundle ID and the SHA-256 of each tire
  file. It never copies tire data.
- The SHA-256 of each study file and each lhre tool that `run.py` imports
  (`study_code`).
- The invalidation keys (`invalidation`).

A value that the run cannot read is `null`, with the reason. The tool never
guesses it. A run with no lhre, BobSim or BobLib commit stops before
`run.py` starts, because its record could not name its versions. In a git worktree, git in the container cannot read the
repositories. Then the commits come from the host, the dirty state is
`null`, and the BobSim and BobLib keys are `null`. With
`LHRE_REQUIRE_GIT=1`, as in CI, a `null` from git stops the run.

### Invalidation keys

Each key is a digest of the content of one input. A commit SHA is never a
key, so a commit that changes only docs does not change a key.

| Key | Input |
| --- | ----- |
| `vehicle` | The parsed values of the vehicle file |
| `tire:<name>` | The bytes of each `.tir` file that the vehicle names |
| `bundle_id` | `bundle_id` in `bundle.yml` next to the vehicle, or `absent` |
| `bundle:<name>` | Each key of `dependency_keys()` in `tools/bundle.py`: the values of `frame`, `axle:front`, `axle:rear`, `setup` and `torque_topology`, and the hash of each tire and source member. The vehicle member is left out, because the `vehicle` key covers that file. There is no such key when there is no bundle. |
| `lhre:<path>` | Each file in the study folder except `provenance.json`, and each lhre module that the study imports |
| `bobsim:<folder>` | The files of each BobSim physics folder: `vehicle`, `analyses`, `interfaces`, `optimization`, `build`, `results` and `tracks` in `bobsim/`, and `Dockerfile`, `uv.lock` and `.python-version` |
| `bobsim:<file>` | Each BobSim module outside those folders that the study imports, for example `app/server/tire_eval.py` |
| `boblib:BobLib` | The files of the pinned BobLib package |

Python files are keyed by their tokens. YAML files are keyed by their
parsed values. A file that does not parse is keyed by its bytes.

These changes do not change a key:

- Markdown, reStructuredText, PDF and image files, in any folder.
- Comments, blank lines and indent width in Python files.
- Comments, layout, key order and number format (`280.0` or `280.00`) in
  YAML files.
- The `status` and `source` of a `{value, status, source}` value in a YAML
  file, for example in `study.yml`.
- BobSim `tests/`, `bobsim/visualization/`, and `app/` modules that the
  study does not import.
- `__pycache__/` folders, and files that git ignores in BobSim and
  BobLib, such as build output.
- The `status` and `source` of a bundle value, and the bundle `status` and
  `release` fields.

The bundle next to the vehicle can also make a result stale. The stale
check reads it when it compares the keys:

- A bundle with `status: superseded` gives `STALE` (`bundle_status`).
- A bundle whose `members.vehicle.sha256` is not the SHA-256 of the vehicle
  file bytes gives `STALE` (`bundle_vehicle`). A bundle with no such hash
  gives `UNKNOWN`.
- A `bundle.yml` that does not parse gives `UNKNOWN`.

So a comment edit in the vehicle file keeps the `vehicle` key. It changes
the bytes, so update the bundle too. `make study` prints a warning when it
records a superseded bundle or a bundle that does not describe the vehicle.

### Check a result

```bash
make stale S=<name>
make stale
```

`make stale S=<name>` reads `studies/<name>/provenance.json`. `make stale`
reads the record of every study. The tool also takes a path to another
`provenance.json`:

```bash
docker compose run --rm -T sim python tools/invalidation.py stale out/<name>/provenance.json
```

The check compares the recorded keys with the current files. It uses the
vehicle in `BOBSIM_VEHICLE`, or the file that `--vehicle PATH` names. It
prints one of these for each result:

| Output | Exit code | Meaning |
| ------ | --------- | ------- |
| `CURRENT <name>` | 0 | Every key is the same. |
| `STALE <name>` and the changed keys | 1 | An input changed. The answer may be the same. Update the study if you need it now. |
| `UNKNOWN <name>` and the keys it cannot compare | 3 | A key was `null` at the run or cannot be read now. Do not treat the result as current. |
| `Cannot read <path>` | 2 | The file is missing, or its JSON is not valid. |

The check informs you. No CI job runs it on the committed studies. With more
than one study, the exit code is the worst result. The order from best to worst is
0, 3, 1, 2.

A `provenance.json` without keys (schema version 1) is never `CURRENT`.
`CURRENT` means that the software inputs did not change. It is not a
hardware approval.
