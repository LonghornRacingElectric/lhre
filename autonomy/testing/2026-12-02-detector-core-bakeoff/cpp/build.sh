#!/usr/bin/env bash
# Release build of the detector. Single translation unit, no dependencies.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
CXX=${CXX:-g++}
# fp-contract=off keeps results bit-identical across x86 and aarch64 (no FMA
# contraction), which matters for the strict filter comparisons.
FLAGS="-O3 -std=c++17 -Wall -Wextra -ffp-contract=off"
if echo 'int main(){}' | $CXX -march=native -x c++ - -o /dev/null 2>/dev/null; then
    FLAGS="$FLAGS -march=native"
fi
$CXX $FLAGS -o build/detector src/main.cpp
