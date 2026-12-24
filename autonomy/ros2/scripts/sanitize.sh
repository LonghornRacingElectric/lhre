#!/usr/bin/env bash
# Build the C++ packages under sanitizers and run their gtests (ADR-020).
#
#   scripts/sanitize.sh address,undefined   # ASan + UBSan, every gtest
#   scripts/sanitize.sh thread              # TSan, core gtests only
#   scripts/sanitize.sh --list              # the packages it rebuilds
#
# Run from ros2/ after a normal `colcon build`, with install/setup.bash
# sourced: only lhr_cpp and the CMake packages that use it are rebuilt, into
# build-san-<mode>/ and install-san-<mode>/, on top of the normal install.
# CI runs each mode in its own job, which first builds what --list prints.
#
# Only gtests run. Python packages that use lhr_cpp (lhr_demo and lhr_gazebo,
# for the component starter) aren't selected: they compile nothing, and colcon
# would run their whole pytest suites outside any sanitizer. TSan runs only
# the tests lhr_add_gtest labels "core" (no ROS), since rclcpp and DDS aren't
# built with TSan and report races of their own.
set -euo pipefail

# lhr_cpp and the packages that use it themselves (depth 1), less the Python
# ones: colcon lists each package's build type last, as "(ros.ament_cmake)"
# or "(ros.ament_python)". Plain --packages-above also takes everything that
# depends on one of them, which since lhr_vehicle uses lhr_cpp is most of the
# workspace, and it took the CI step from 1.5 to 12 minutes. A listing needs
# no log directory.
select_packages() {
  local listing selected
  listing=$(colcon --log-base /dev/null list --packages-above-depth 1 lhr_cpp) || return 1
  selected=$(awk -F '\t' '$3 ~ /cmake\)$/ { print $1 }' <<< "$listing")
  if [ -z "$selected" ]; then
    echo "sanitize.sh: no CMake package here uses lhr_cpp. Run from ros2/." >&2
    return 1
  fi
  echo "$selected"
}

mode=${1:?usage: scripts/sanitize.sh address,undefined|thread|--list}
case "$mode" in
  address,undefined) label=gtest ;;
  thread) label=core ;;
  --list) select_packages; exit ;;
  *) echo "unknown mode $mode: use address,undefined or thread" >&2; exit 2 ;;
esac
selection=$(select_packages)
mapfile -t packages <<< "$selection"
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
arch=$(uname -m)
run=()
if setarch "$arch" -R true 2>/dev/null; then
  run=(setarch "$arch" -R)
  echo "sanitize.sh: running the tests with ASLR off (setarch -R)"
else
  echo "sanitize.sh: setarch -R is refused here, so ASLR stays on"
fi

# Then check the runtime starts every time here, as the tests will run it. A
# failed start shows as "unexpected memory mapping" or a crash before main;
# where it happens at all it's most starts (70% in the hil image), so ten
# clean starts rule it out. Retrying the tests can't make that reliable, so
# with LHR_REQUIRE_SANITIZERS set (CI) the script fails now, naming the fix,
# instead of at random later. vm.mmap_rnd_bits itself is root-only.
probe=$(mktemp -d)
trap 'rm -rf "$probe"' EXIT
echo 'int main(void) { return 0; }' > "$probe/probe.c"
if cc -fsanitize="$mode" "$probe/probe.c" -o "$probe/probe" 2>/dev/null; then
  starts=0
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if "${run[@]}" "$probe/probe" > /dev/null 2>&1; then
      starts=$((starts + 1))
    fi
  done
  echo "sanitize.sh: the $mode runtime started $starts of 10 times"
  if [ "$starts" -lt 10 ]; then
    hint="Allow setarch -R (Docker: --security-opt seccomp=unconfined) or"
    hint="$hint lower vm.mmap_rnd_bits to 28."
    if [ -n "${LHR_REQUIRE_SANITIZERS:-}" ]; then
      echo "sanitize.sh: LHR_REQUIRE_SANITIZERS is set and this host can't" \
        "start the $mode runtime reliably. $hint" >&2
      exit 1
    fi
    echo "sanitize.sh: tests may fail without a bug: the $mode runtime" \
      "doesn't always start here. $hint" >&2
  fi
else
  echo "sanitize.sh: couldn't build a $mode probe; not checking the runtime"
fi

echo "sanitize.sh: rebuilding ${packages[*]}"
colcon build --packages-select "${packages[@]}" --build-base "$build" \
  --install-base "$install" \
  --cmake-args -DLHR_SANITIZE="$mode" -DCMAKE_BUILD_TYPE=RelWithDebInfo

# ctest passes a label filter that matches nothing, so count first: a pass
# that ran no tests must not look like one that found no bugs.
total=0
for dir in "$build"/*/; do
  [ -f "$dir/CTestTestfile.cmake" ] || continue
  n=$(ctest --test-dir "$dir" -N -L "$label" | sed -n 's/^Total Tests: *//p')
  total=$((total + ${n:-0}))
done
if [ "$total" -eq 0 ]; then
  echo "sanitize.sh: no tests labeled $label in $build; nothing to run" \
    "under $mode." >&2
  exit 1
fi
echo "sanitize.sh: $total tests labeled $label"

status=0
"${run[@]}" colcon test --packages-select "${packages[@]}" --build-base "$build" \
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
