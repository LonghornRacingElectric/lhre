# cmake -P: lhr_sanitizer_started() on each kind of run seen, or possible, on
# hosts where the sanitizer runtime doesn't always start.
# Script mode starts with old policies, under which if() reads TRUE and FALSE
# as names to look up.
cmake_minimum_required(VERSION 3.22)
include(${CMAKE_CURRENT_LIST_DIR}/sanitizer_started.cmake)

set(failures "")
macro(expect want rc out)
  lhr_sanitizer_started("${rc}" "${out}" got)
  if(NOT "${got}" STREQUAL "${want}")
    string(APPEND failures "\n  rc=\"${rc}\" out=\"${out}\": want ${want}, got ${got}")
  endif()
endmacro()

# Started: exited, cleanly or after a report.
expect(TRUE "0" "")
expect(TRUE "1" "==12==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x6")
expect(TRUE "66" "WARNING: ThreadSanitizer: data race (pid=7)")
expect(TRUE "1" "main.cpp:9:12: runtime error: signed integer overflow")
# Started: killed by a signal after a real report.
expect(TRUE "Segmentation fault" "==3==ERROR: AddressSanitizer: SEGV on unknown address")
# Didn't start: the runtime refused the address layout, with an exit code.
expect(FALSE "66" "FATAL: ThreadSanitizer: unexpected memory mapping 0x7f1e2d400000")
# Didn't start: a silent segfault.
expect(FALSE "Segmentation fault" "")
# Didn't start: the runtime crashed starting and printed only DEADLYSIGNAL.
expect(FALSE "Segmentation fault" "ThreadSanitizer:DEADLYSIGNAL")
expect(FALSE "Segmentation fault" "AddressSanitizer:DEADLYSIGNAL\nAddressSanitizer:DEADLYSIGNAL")

if(failures)
  message(FATAL_ERROR "lhr_sanitizer_started() misjudged:${failures}")
endif()
message(STATUS "lhr_sanitizer_started() judged every case right")
