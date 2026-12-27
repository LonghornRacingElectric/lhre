#!/usr/bin/env bash
# Runs the checks that CI runs, for the files that changed since origin/main.
# See tools/check/README.md. Works on Linux, macOS and Git Bash on Windows.
# no set -e: every check runs, and the failures are listed at the end.
set -u

usage() {
  cat <<'EOF'
Usage: tools/check/check.sh [--fast | --all | --hook | --pre-push] [PATH...]

  (no flag)  Lint, then each changed area's local tests.
  PATH...    Check only these folders or files. Their areas' tests run even
             with no change there, and Bazel tests only //PATH/... .
  --fast     Lint only. It takes seconds.
  --all      Lint, then every area's local tests, as if every file changed.
  --hook     The Claude Code Stop hook: --fast, exit 2 on a failure.
  --pre-push The git pre-push hook: --fast, and a missing tool is a skip.
  --rev SHA  With --pre-push: check the files of commit SHA, not new files.
EOF
}

mode=changed
rev=""
args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --fast) mode=fast ;;
    --all) mode=all ;;
    --hook) mode=hook ;;
    --pre-push) mode=pre-push ;;
    --rev) rev="${2:-}"; [ -n "$rev" ] || { usage >&2; exit 2; }; shift ;;
    -h | --help) usage; exit 0 ;;
    -*) usage >&2; exit 2 ;;
    *) args+=("$1") ;;
  esac
  shift
done

root="$(git rev-parse --show-toplevel 2>/dev/null)" || { echo "check.sh: not in a git checkout" >&2; exit 2; }
root_abs="$(cd "$root" && pwd -P)" || exit 2
# A PATH is relative to where you ran the script. Make it relative to the root.
scope=()
whole=false
for arg in "${args[@]+"${args[@]}"}"; do
  if [ -d "$arg" ]; then
    abs="$(cd "$arg" && pwd -P)"
  elif [ -e "$arg" ]; then
    abs="$(cd "$(dirname "$arg")" && pwd -P)/$(basename "$arg")"
  else
    echo "check.sh: no such path: $arg" >&2
    exit 2
  fi
  case "$abs" in
    "$root_abs") whole=true ;; # the whole repo: no limit
    "$root_abs"/*) scope+=("${abs#"$root_abs"/}") ;;
    *) echo "check.sh: $arg is outside the repo" >&2; exit 2 ;;
  esac
done
# A PATH that is the repo root checks the whole repo, even next to other PATHs.
if $whole; then scope=(); fi
cd "$root" || exit 2

# The hook sends its output to Claude on stderr. Everyone else reads stdout.
if [ "$mode" = hook ]; then exec 3>&2; else exec 3>&1; fi
say() { printf '%s\n' "$*" >&3; }

# Claude Code passes the hook a JSON object on stdin. Only session_id is used.
session=default
if [ "$mode" = hook ] && [ ! -t 0 ]; then
  session="$(tr -d '\n' | sed -n 's/.*"session_id" *: *"\([A-Za-z0-9_-]*\)".*/\1/p')"
  session="${session:-default}"
fi

# The base is where this branch left origin/main. A shallow clone may not have
# that commit. Then diff against origin/main itself, which lists more files
# but never fewer.
warn_base=""
# With --rev, the pre-push hook checks the commit being pushed, not the
# working tree.
tip="${rev:-HEAD}"
if git rev-parse -q --verify origin/main >/dev/null; then
  base="$(git merge-base "$tip" origin/main 2>/dev/null)" || base=origin/main
else
  # With no origin/main, every tracked file counts as changed.
  base="$(git hash-object -t tree /dev/null)"
  warn_base="No origin/main, so every file counts as changed. Run git fetch origin main."
fi
# --no-renames lists a renamed file's old path too, as CI's Changes job does.
if [ -n "$rev" ]; then
  diff_cmd=(git diff --name-only --no-renames "$base" "$rev")
else
  diff_cmd=(git diff --name-only --no-renames "$base")
fi
if ! diff_out="$("${diff_cmd[@]}" 2>&1)"; then
  echo "check.sh: ${diff_cmd[*]} failed: $diff_out" >&2
  exit 2
fi
if [ -n "$rev" ]; then
  changed="$(printf '%s\n' "$diff_out" | grep . | sort -u)"
else
  changed="$( { printf '%s\n' "$diff_out"; git ls-files --others --exclude-standard; } | grep . | sort -u)"
fi

[ -z "$warn_base" ] || say "WARN  $warn_base"

in_scope() {
  local p
  [ "${#scope[@]}" -eq 0 ] && return 0
  for p in "${scope[@]}"; do
    case "$1" in "$p" | "$p"/*) return 0 ;; esac
  done
  return 1
}
if [ "${#scope[@]}" -gt 0 ]; then
  kept=""
  while IFS= read -r f; do
    [ -n "$f" ] && in_scope "$f" && kept+="$f"$'\n'
  done <<<"$changed"
  changed="${kept%$'\n'}"
fi

# The checks read files on disk, and some read the whole repo. So the tracked
# files must match the commit being pushed.
if [ -n "$rev" ] && ! git diff --quiet "$rev"; then
  echo "check.sh: tracked files have uncommitted edits, so the check would not test the commit that you push. Commit or stash them, then push again:" >&2
  git diff --name-only "$rev" | sed 's/^/  /' >&2
  exit 1
fi

if { [ "$mode" = hook ] || [ "$mode" = pre-push ]; } && [ -z "$changed" ]; then
  exit 0
fi

PY=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c "" >/dev/null 2>&1; then
    PY="$candidate"
    break
  fi
done

log_dir="$(mktemp -d)"
trap 'rm -rf "$log_dir"' EXIT
failed=()
skipped=()
n=0

# run NAME COMMAND... runs one check, keeps its output and shows it on failure.
# Bazel exits 4 when the targets hold no tests. That is not a failure.
bazel_test() {
  local rc=0
  bazel test ${bazel_flags[@]+"${bazel_flags[@]}"} --test_output=errors "$@" || rc=$?
  [ "$rc" -eq 4 ] && return 0
  return "$rc"
}

run() {
  local name="$1"
  shift
  n=$((n + 1))
  local log="$log_dir/$n.log"
  local start=$SECONDS
  if "$@" >"$log" 2>&1; then
    say "PASS  $name ($((SECONDS - start)) s)"
  else
    say "FAIL  $name ($((SECONDS - start)) s): $*"
    tail -n 40 "$log" | sed 's/^/      /' >&3
    failed+=("$name")
  fi
}

# need NAME TOOL HINT: true when TOOL is on PATH. Otherwise the check fails,
# except in the hooks, where a missing tool must not block an agent or a push.
need() {
  if command -v "$2" >/dev/null 2>&1; then
    return 0
  fi
  if [ "$mode" = hook ] || [ "$mode" = pre-push ]; then
    skipped+=("$1: no $2 ($3)")
  else
    say "FAIL  $1: $2 is not installed. $3"
    failed+=("$1")
  fi
  return 1
}

leave_to_ci() {
  skipped+=("$1: CI job '$2' runs it ($3)")
}

shellcheck_changed() {
  local files=()
  local f
  while IFS= read -r f; do
    [ -f "$f" ] || continue
    case "$f" in
      autonomy/* | simulation/bobsim/*) continue ;;
      *.sh | *.bash | apps/BEVO/dashd/deploy/labwc-autostart | apps/job_runner/deploy/bridge | tools/githooks/pre-push) files+=("$f") ;;
    esac
  done <<<"$changed"
  [ "${#files[@]}" -eq 0 ] || uv run --group lint shellcheck --severity=warning "${files[@]}"
}

say "Checking $(printf '%s\n' "$changed" | grep -c .) changed file(s) against ${base:0:12}${scope[*]+ in ${scope[*]}}."

changed_py() {
  local f
  while IFS= read -r f; do
    case "$f" in *.py | *.pyi) [ -f "$f" ] && printf '%s\n' "$f" ;; esac
  done <<<"$changed"
}

# ruff in the quick modes: only the changed Python files, so a stray file
# elsewhere does not block a turn or a push.
ruff_quick() {
  local files=()
  local f
  while IFS= read -r f; do
    [ -n "$f" ] && files+=("$f")
  done < <(changed_py)
  # A config change can add findings in any file.
  if printf '%s\n' "$changed" | grep -qxE '(autonomy/)?ruff\.toml|pyproject\.toml'; then
    uv run --group lint ruff check
  elif [ "${#files[@]}" -gt 0 ]; then
    uv run --group lint ruff check --force-exclude "${files[@]}"
  fi
}

# Lint: the CI Lint job. It always runs and takes seconds.
if need ruff uv "Install uv: https://docs.astral.sh/uv/"; then
  if [ "$mode" = changed ] || [ "$mode" = all ]; then
    # ruff reads a file that you name as Python, so pass it folders and .py
    # files only. --force-exclude keeps ruff.toml's excludes for a named path.
    ruff_paths=()
    for p in "${scope[@]+"${scope[@]}"}"; do
      case "$p" in *.py | *.pyi) ruff_paths+=("$p") ;; *) [ -d "$p" ] && ruff_paths+=("$p") ;; esac
    done
    if [ "${#scope[@]}" -eq 0 ] || [ "${#ruff_paths[@]}" -gt 0 ]; then
      run "ruff" uv run --group lint ruff check --force-exclude "${ruff_paths[@]+"${ruff_paths[@]}"}"
    fi
  else
    run "ruff (changed files)" ruff_quick
  fi
  run "shellcheck (changed scripts)" shellcheck_changed
  if [ "$mode" = all ] || printf '%s\n' "$changed" | grep -q '^\.github/workflows/'; then
    run "actionlint" uv run --group lint actionlint
  fi
fi
run "no switched-off tests" bash tools/lint/no_switched_off_tests.sh
run "shell scripts stop on a failure" bash tools/lint/shell_stops_on_failure.sh
if [ -n "$PY" ]; then
  run "skill stubs" "$PY" tools/skills/sync.py --check
  run "docs references" "$PY" tools/docs_check/docs_check.py
else
  need "skill stubs and docs references" python3 "Install Python 3"
fi

if [ "$mode" = changed ] && [ -z "$changed" ] && [ "${#scope[@]}" -eq 0 ]; then
  say "NOTE  Nothing changed since origin/main, so no area tests ran. Use --all to run them."
elif [ "$mode" = changed ] || [ "$mode" = all ]; then
  changes_flags=(--event pull_request)
  [ "$mode" = all ] && changes_flags+=(--everything)
  # With a PATH, its areas run as if a file in it changed.
  area_input="$changed"
  for p in "${scope[@]+"${scope[@]}"}"; do
    if [ -d "$p" ]; then area_input+=$'\n'"$p/x"; else area_input+=$'\n'"$p"; fi
  done
  if ! areas="$(printf '%s\n' "$area_input" | "${PY:-python3}" tools/ci/changes.py "${changes_flags[@]}" 2>&1)"; then
    say "FAIL  area map (tools/ci/changes.py): $areas"
    failed+=("area map")
    areas=""
  fi
  on() { printf '%s\n' "$areas" | grep -qx "$1=true"; }

  if on bazel && need bazel bazel "Install Bazelisk as 'bazel': https://github.com/bazelbuild/bazelisk"; then
    bazel_flags=()
    # Remote execution needs a BuildBuddy key in .bazelrc.user (README.md).
    if ! grep -qE 'x-buildbuddy-api-key|--config=(local|offline)' .bazelrc.user 2>/dev/null; then
      bazel_flags=(--config=local)
      say "NOTE  No BuildBuddy key in .bazelrc.user, so Bazel builds on this machine. The first run is slow."
    fi
    run "format (clang-format)" bazel run ${bazel_flags[@]+"${bazel_flags[@]}"} //tools/format:check
    targets=()
    for p in "${scope[@]+"${scope[@]}"}"; do
      case "$p" in
        autonomy | autonomy/* | simulation | simulation/* | docs | docs/* | mkdocs.yml) ;;
        *)
          [ -d "$p" ] || p="$(dirname "$p")"
          # With no BUILD file at or below the folder, test the package that
          # holds it: the nearest parent with its own BUILD file. A folder in
          # no package adds no target.
          if [ -z "$(find "$p" \( -name BUILD -o -name BUILD.bazel \) -print -quit 2>/dev/null)" ]; then
            p="$(dirname "$p")"
            while [ "$p" != . ] && [ ! -e "$p/BUILD" ] && [ ! -e "$p/BUILD.bazel" ]; do
              p="$(dirname "$p")"
            done
          fi
          if [ "$p" != . ]; then targets+=("//$p/..."); fi
          ;;
      esac
    done
    # With no PATH, test everything. A PATH outside Bazel adds no target.
    [ "${#scope[@]}" -gt 0 ] || targets=(//...)
    if [ "${#targets[@]}" -gt 0 ]; then
      run "bazel test ${targets[*]}" bazel_test "${targets[@]}"
    fi
  fi

  if on docs && need docs uv "Install uv: https://docs.astral.sh/uv/"; then
    run "docs build (mkdocs --strict)" uv run --group docs mkdocs build --strict --site-dir "$log_dir/site"
    run "docs nav hook test" uv run --group docs python -m unittest tools.docs.nav_hook_test
  fi

  if on runner && need "HIL dashboard tests" node "Install Node.js"; then
    run "HIL dashboard tests" node --test apps/job_runner/*.test.mjs
  fi

  if on teleop; then
    if need "teleop page tests" node "Install Node.js"; then
      run "teleop page tests" node --test autonomy/ros2/src/lhr_teleop_page/test/*.test.mjs
    fi
    leave_to_ci "teleop page in Chrome" "Teleop page" "see autonomy/ros2/src/lhr_teleop_page/README.md#tests"
  fi

  if on logsync && need "logsync" uv "Install uv: https://docs.astral.sh/uv/"; then
    run "logsync" uv run --directory apps/telemetry/stack/logsync --no-project --python 3.11 --with-requirements requirements.txt python -m unittest logsync_test
  fi

  if on sim; then
    if [ -e simulation/bobsim/.git ] && command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
      # make test is make smoke, then make unit: what the CI job runs.
      run "simulation tests" make -C simulation test
    else
      leave_to_ci "simulation" "Simulation fast checks" "needs Docker and the simulation/bobsim submodule"
    fi
  fi
  on car && leave_to_ci "FourPost" "FourPost" "slow, see simulation/README.md"
  on autonomy && leave_to_ci "autonomy" "Autonomy (colcon)" "see autonomy/AGENTS.md to run colcon test"
  on ios && leave_to_ci "phone e-stop app" "Phone e-stop app (iOS)" "needs a Mac with Xcode, see autonomy/ios/phone_estop/README.md"
  on bevo && leave_to_ci "BEVO" "BEVO Pi binaries, BEVO dash frontend" "Bazel covers its host tests; the verify skill has the npm steps"
  on telemetry && leave_to_ci "telemetry stack" "Telemetry" "Docker Compose integration tests"
  on kafka_plugin && leave_to_ci "Grafana Kafka plugin" "Grafana Kafka plugin" "npm and Go steps, see docs/testing.md"
  on website && leave_to_ci "autonomous website" "Autonomous website" "python build.py, see autonomy/website/README.md"
  on viewer && leave_to_ci "telemetry viewer" "Telemetry viewer" "npm run typecheck, lint and build in its folder"
fi

for s in "${skipped[@]+"${skipped[@]}"}"; do
  say "SKIP  $s"
done

tries_file="${TMPDIR:-/tmp}/lhre-check-$session.tries"
if [ "${#failed[@]}" -eq 0 ]; then
  [ "$mode" = hook ] && rm -f "$tries_file"
  if [ "${#skipped[@]}" -gt 0 ]; then
    say "Passed what ran. ${#skipped[@]} check(s) did not run (SKIP above). Run them, or say that you did not."
  else
    say "All checks passed."
  fi
  exit 0
fi

say "Failed: ${failed[*]}"
if [ "$mode" = pre-push ]; then
  say "Fix the failures, then push again. git push --no-verify skips this check."
fi
if [ "$mode" != hook ]; then
  exit 1
fi

# Exit 2 sends Claude back to fix the failure. The hook blocks 2 failing
# stops, then lets the third through and says so, so that a check that the
# agent cannot fix does not loop forever.
# The count stays at 3 after that, so later stops pass too. Only a pass
# resets it.
tries=$(($(cat "$tries_file" 2>/dev/null || echo 0) + 1))
if [ "$tries" -gt 3 ]; then
  exit 0
fi
echo "$tries" >"$tries_file"
if [ "$tries" -eq 3 ]; then
  printf '{"systemMessage": "tools/check/check.sh --fast still fails after 3 tries: %s. The hook stops asking until the checks pass. CI will fail too."}\n' "${failed[*]}"
  exit 0
fi
if [ "$tries" -eq 2 ]; then
  say "Fix the failures above, then run tools/check/check.sh --fast. This is the last blocked stop. The next failing stop goes through with a warning."
else
  say "Fix the failures above, then run tools/check/check.sh --fast. Blocked stop $tries of 2."
fi
exit 2
