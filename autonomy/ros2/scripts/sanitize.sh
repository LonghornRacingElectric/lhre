#!/usr/bin/env bash
# Build the C++ packages under sanitizers and run their gtests (ADR-020).
#
#   scripts/sanitize.sh address,undefined   # ASan + UBSan, every gtest
#   scripts/sanitize.sh thread              # TSan, core gtests only
#
# Run from ros2/ after a normal `colcon build`, with install/setup.bash
# sourced: only lhr_cpp and the packages that use it are rebuilt, into
# build-san-<mode>/ and install-san-<mode>/, on top of the normal install.
# CI runs both modes.
#
# Only gtests run. The Python bindings can't load a sanitizer runtime, and
# TSan runs only the tests lhr_add_gtest labels "core" (no ROS), since rclcpp
# and DDS aren't built with TSan and report races of their own.
set -euo pipefail

mode=${1:?usage: scripts/sanitize.sh address,undefined|thread}
case "$mode" in
  address,undefined) label=gtest ;;
  thread) label=core ;;
  *) echo "unknown mode $mode: use address,undefined or thread" >&2; exit 2 ;;
esac
name=${mode//,/-}
build=build-san-$name
install=install-san-$name

# Fail on the first report, with a readable stack.
export ASAN_OPTIONS=${ASAN_OPTIONS:-detect_leaks=1:abort_on_error=0}
export UBSAN_OPTIONS=${UBSAN_OPTIONS:-print_stacktrace=1:halt_on_error=1}
export TSAN_OPTIONS=${TSAN_OPTIONS:-halt_on_error=1:second_deadlock_stack=1}

# GCC 13's sanitizer runtimes often fail to start under high mmap
# randomization (some recent x86 kernels). Without ASLR they always start, so
# run the tests that way wherever setarch is allowed; Docker's default
# seccomp profile refuses it.
run=()
if setarch "$(uname -m)" -R true 2>/dev/null; then
  run=(setarch "$(uname -m)" -R)
fi

colcon build --packages-above lhr_cpp --build-base "$build" \
  --install-base "$install" \
  --cmake-args -DLHR_SANITIZE="$mode" -DCMAKE_BUILD_TYPE=RelWithDebInfo
status=0
"${run[@]}" colcon test --packages-above lhr_cpp --build-base "$build" \
  --install-base "$install" --ctest-args -L "$label" \
  --return-code-on-test-failure --event-handlers console_cohesion+ || status=$?
colcon test-result --test-result-base "$build" || true
if [ "$status" -ne 0 ] &&
    grep -rqs "unexpected memory mapping" "$build"/*/Testing "$build"/*/test_results; then
  echo "The $mode runtime failed to start on this host (unexpected memory" \
    "mapping), not necessarily a bug in the code. Run on a host with" \
    "vm.mmap_rnd_bits at 28 or less, or where setarch -R is allowed" \
    "(Docker needs --security-opt seccomp=unconfined)." >&2
fi
exit "$status"
