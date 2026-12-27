#!/usr/bin/env bash
# Makes git use tools/githooks for this clone. Run once after you clone.
# git config lhre.noHooks true turns this off for a clone.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
quiet=false
[ "${1:-}" = --quiet ] && quiet=true

if [ "$(git config --bool lhre.noHooks || true)" = true ]; then
  if [ "$(git config --local core.hooksPath || true)" = tools/githooks ]; then
    git config --local --unset core.hooksPath
  fi
  $quiet || echo "lhre.noHooks is true, so the git hooks are off for this clone."
  exit 0
fi
# Any scope counts: a local value would hide a global one, such as a company
# secret scanner.
current="$(git config core.hooksPath || true)"
if [ -n "$current" ] && [ "$current" != tools/githooks ]; then
  echo "core.hooksPath is already $current. Not changed. See tools/githooks/README.md." >&2
  exit 0
fi
hooks_dir="$(git rev-parse --git-path hooks)"
own=""
if [ -d "$hooks_dir" ]; then
  own="$(find "$hooks_dir" -maxdepth 1 \( -type f -o -type l \) ! -name '*.sample')"
fi
if [ -z "$current" ] && [ -n "$own" ]; then
  echo "$hooks_dir has hooks of your own, which tools/githooks would replace. Not changed." >&2
  exit 0
fi
git config --local core.hooksPath tools/githooks
$quiet || echo "Git hooks installed: tools/githooks/pre-push runs before each push."
