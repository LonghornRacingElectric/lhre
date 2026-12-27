#!/usr/bin/env bash
# Fails when a test is switched off. CI's Lint job and tools/check/check.sh run it.
# no set -e: git grep exits 1 on no match, which is the good result.
set -u
cd "$(git rev-parse --show-toplevel)" || exit 2

found=0
# git grep exits 1 on no match. A higher code is a broken pathspec, so it must fail.
scan() {
  rc=0
  git grep -nE "$@" || rc=$?
  [ "$rc" -le 1 ] || exit "$rc"
  [ "$rc" -eq 1 ] || found=1
}
scan 'flaky *= *True|enable_tests *= *False' -- '*BUILD' '*BUILD.bazel' '*.bzl' ':!tools/firmware/firmware_project.bzl'
scan '(^|[^[:alnum:]_])(DISABLED_|GTEST_SKIP)' -- '*.cc' '*.cpp' '*.cxx' '*.h' '*.hh' '*.hpp'
# skipif stays allowed: a platform guard is not a switched-off test.
scan '(^|[^[:alnum:]_])(mark\.(skip|xfail)|unittest\.(skip|expectedFailure))([^[:alnum:]_]|$)|^[[:space:]]*@(skip|expectedFailure)([^[:alnum:]_]|$)' -- '*.py'
# A guard that is always true is a skip too, and so is the flag that unittest reads.
scan '[Ss]kip[Ii]f\([[:space:]]*(condition[[:space:]]*=[[:space:]]*)?("?True"?|1)[[:space:]]*[,)]|skipUnless\([[:space:]]*(False|0)[[:space:]]*[,)]|__unittest_skip__' -- '*.py'
# A decorator that ends in .skip or .xfail, such as an aliased pytest.mark.
scan '^[[:space:]]*@[[:alnum:]_.]*\.(skip|xfail)([^[:alnum:]_]|$)' -- '*.py'
if [ "$found" -eq 1 ]; then
  echo "::error::A test is switched off (flaky, enable_tests = False, DISABLED_, GTEST_SKIP, or a pytest/unittest skip). Fix or delete it." >&2
  exit 1
fi
