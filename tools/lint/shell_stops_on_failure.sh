#!/usr/bin/env bash
# Fails when a shell script can continue past a failed command and still exit 0.
# CI's Lint job and tools/check/check.sh run it. See README.md in this folder.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

files="$(git -c core.quotePath=false ls-files --cached --others --exclude-standard)"

# A variable, because bash 3.2 on macOS cannot parse this regex inline.
shell_re='^#!.*[/[:space:]](ba|da|z)?sh([[:space:]]|$)'
found=0
scripts=0
report() {
  echo "::error file=$1::$2" >&2
  found=1
}
while IFS= read -r f; do
  # Dated campaigns are records of a run. The Grafana plugin is vendored.
  case "$f" in autonomy/testing/20* | apps/telemetry/stack/ingest/grafana-kafka-datasource/*) continue ;; esac
  # A deleted file is still in the index. A link points to a file of its own.
  if [ ! -f "$f" ] || [ -L "$f" ]; then continue; fi
  # A file with no shebang is sourced, so its caller sets the options.
  shebang=""
  IFS= read -r shebang 2>/dev/null <"$f" || true
  [[ "$shebang" =~ $shell_re ]] || continue
  scripts=$((scripts + 1))
  if ! grep -qE '^set -([a-zA-Z]*e|.* -e|.*errexit)|^# no set -e: .' "$f"; then
    report "$f" "Add 'set -euo pipefail', or a line '# no set -e: <why>' if the script handles each failure itself."
  fi
  if grep -qE '^[^#]*\| *tee( |$)' "$f" && ! grep -qE '^set .*pipefail' "$f"; then
    report "$f" "'command | tee' hides the exit code of the command. Add 'set -o pipefail'."
  fi
done <<<"$files"
# This script is one of them, so 0 means that the search is broken.
if [ "$scripts" -eq 0 ]; then
  echo "shell_stops_on_failure.sh: found no shell script to check" >&2
  exit 1
fi
exit "$found"
