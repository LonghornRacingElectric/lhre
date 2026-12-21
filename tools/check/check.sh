#!/usr/bin/env bash
# Runs the checks that CI runs, for the files that changed since origin/main.
# See tools/check/README.md. Works on Linux, macOS and Git Bash on Windows.
set -u

usage() {
  cat <<'EOF'
Usage: tools/check/check.sh [--fast | --all | --hook]

  (no flag)  Lint, then each changed area's local tests.
  --fast     Lint only. It takes seconds.
  --all      Lint, then every area's local tests, as if every file changed.
  --hook     The Claude Code Stop hook: --fast, exit 2 on a failure.
EOF
}

mode=changed
case "${1:-}" in
  "") ;;
  --fast) mode=fast ;;
  --all) mode=all ;;
  --hook) mode=hook ;;
  -h | --help) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac

root="$(git rev-parse --show-toplevel 2>/dev/null)" || { echo "check.sh: not in a git checkout" >&2; exit 2; }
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
if git rev-parse -q --verify origin/main >/dev/null; then
  base="$(git merge-base HEAD origin/main 2>/dev/null)" || base=origin/main
else
  # With no origin/main, every tracked file counts as changed.
  base="$(git hash-object -t tree /dev/null)"
  warn_base="No origin/main, so every file counts as changed. Run git fetch origin main."
fi
# --no-renames lists a renamed file's old path too, as CI's Changes job does.
if ! diff_out="$(git diff --name-only --no-renames "$base" 2>&1)"; then
  echo "check.sh: git diff against $base failed: $diff_out" >&2
  exit 2
fi
changed="$( { printf '%s\n' "$diff_out"; git ls-files --others --exclude-standard; } | grep . | sort -u)"

[ -z "$warn_base" ] || say "WARN  $warn_base"
if [ "$mode" = hook ] && [ -z "$changed" ]; then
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
# except in the hook, where a missing tool is not something the agent can fix.
need() {
  if command -v "$2" >/dev/null 2>&1; then
    return 0
  fi
  if [ "$mode" = hook ]; then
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
      *.sh | *.bash | apps/BEVO/dashd/deploy/labwc-autostart | apps/job_runner/deploy/bridge) files+=("$f") ;;
    esac
  done <<<"$changed"
  [ "${#files[@]}" -eq 0 ] || uv run --group lint shellcheck --severity=warning "${files[@]}"
}

say "Checking $(printf '%s\n' "$changed" | grep -c .) changed file(s) against ${base:0:12}."

changed_py() {
  local f
  while IFS= read -r f; do
    case "$f" in *.py | *.pyi) [ -f "$f" ] && printf '%s\n' "$f" ;; esac
  done <<<"$changed"
}

# ruff: the whole repo in the full modes, as CI does. In the quick modes, only
# the changed Python files, so a stray file elsewhere does not block a turn.
ruff_quick() {
  local files=()
  local f
  while IFS= read -r f; do
    [ -n "$f" ] && files+=("$f")
  done < <(changed_py)
  # A config change can add findings in any file.
  if printf '%s\n' "$changed" | grep -qxE 'ruff\.toml|pyproject\.toml'; then
    uv run --group lint ruff check
  elif [ "${#files[@]}" -gt 0 ]; then
    uv run --group lint ruff check --force-exclude "${files[@]}"
  fi
}

# Lint: the CI Lint job. It always runs and takes seconds.
if need ruff uv "Install uv: https://docs.astral.sh/uv/"; then
  if [ "$mode" = changed ] || [ "$mode" = all ]; then
    run "ruff" uv run --group lint ruff check
  else
    run "ruff (changed files)" ruff_quick
  fi
  run "shellcheck (changed scripts)" shellcheck_changed
  if [ "$mode" = all ] || printf '%s\n' "$changed" | grep -q '^\.github/workflows/'; then
    run "actionlint" uv run --group lint actionlint
  fi
fi
run "no switched-off tests" bash tools/lint/no_switched_off_tests.sh
if [ -n "$PY" ]; then
  run "skill stubs" "$PY" tools/skills/sync.py --check
  run "docs references" "$PY" tools/docs_check/docs_check.py
else
  need "skill stubs and docs references" python3 "Install Python 3"
fi

if [ "$mode" = changed ] && [ -z "$changed" ]; then
  say "NOTE  Nothing changed since origin/main, so no area tests ran. Use --all to run them."
elif [ "$mode" = changed ] || [ "$mode" = all ]; then
  changes_flags=(--event pull_request)
  [ "$mode" = all ] && changes_flags+=(--everything)
  if ! areas="$(printf '%s\n' "$changed" | "${PY:-python3}" tools/ci/changes.py "${changes_flags[@]}" 2>&1)"; then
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
    run "bazel test //..." bazel test ${bazel_flags[@]+"${bazel_flags[@]}"} --test_output=errors //...
  fi

  if on docs && need docs uv "Install uv: https://docs.astral.sh/uv/"; then
    run "docs build (mkdocs --strict)" uv run --group docs mkdocs build --strict --site-dir "$log_dir/site"
    run "docs nav hook test" uv run --group docs python -m unittest tools.docs.nav_hook_test
  fi

  if on runner && need "HIL dashboard tests" node "Install Node.js"; then
    run "HIL dashboard tests" node --test apps/job_runner/*.test.mjs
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
  on bevo && leave_to_ci "BEVO" "BEVO Pi binaries" "Bazel test //... covers its host tests"
  on telemetry && leave_to_ci "telemetry stack" "Telemetry" "Docker Compose integration tests"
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
