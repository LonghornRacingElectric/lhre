#!/usr/bin/env bash
# Makes git use tools/githooks for this clone. Run once after you clone.
set -u
cd "$(git rev-parse --show-toplevel)" || exit 1
current="$(git config --local core.hooksPath || true)"
if [ -n "$current" ] && [ "$current" != tools/githooks ]; then
  echo "core.hooksPath is already $current. Not changed." >&2
  exit 0
fi
git config --local core.hooksPath tools/githooks
[ "${1:-}" = --quiet ] || echo "Git hooks installed: tools/githooks/pre-push runs before each push."
