# Builds test/cmake/sanitize under one LHR_SANITIZE setting, runs a planted
# bug and expects the sanitizer's report, then expects a clean run with no
# bug. Called by the sanitize_* tests in CMakeLists.txt with CASE, MODE,
# EXPECT, SOURCE, BINARY, PREFIX_FILE and EXTRAS.

execute_process(
  COMMAND ${CMAKE_COMMAND} -C ${PREFIX_FILE} -DLHR_CPP_EXTRAS=${EXTRAS}
    -DLHR_SANITIZE=${MODE} -S ${SOURCE} -B ${BINARY}
  RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE out)
if(rc)
  message(FATAL_ERROR "configure with LHR_SANITIZE=${MODE} failed:\n${out}")
endif()
execute_process(COMMAND ${CMAKE_COMMAND} --build ${BINARY}
  RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE out)
if(rc)
  message(FATAL_ERROR "build with LHR_SANITIZE=${MODE} failed:\n${out}")
endif()

execute_process(COMMAND uname -m OUTPUT_VARIABLE arch
  OUTPUT_STRIP_TRAILING_WHITESPACE)
# Usable only if it can actually turn ASLR off here; Docker's default seccomp
# profile refuses it.
find_program(SETARCH setarch)
set(no_aslr "")
if(SETARCH)
  execute_process(COMMAND ${SETARCH} ${arch} -R true
    RESULT_VARIABLE setarch_rc OUTPUT_QUIET ERROR_QUIET)
  if(setarch_rc EQUAL 0)
    set(no_aslr ${SETARCH} ${arch} -R)
  endif()
endif()

# Under high mmap randomization (some recent x86 kernels) GCC 13's sanitizer
# runtimes often fail to start, "unexpected memory mapping", before any of
# our code runs; sometimes the process just segfaults, silently. Without
# ASLR they start, so runs go through setarch -R where it works. Where it
# doesn't, a run that failed to start is tried again, up to 20 times; a run
# that started is judged as it is, so a real report is never retried away.
# For this program, a crash with no sanitizer output can only be a failed
# start: a started runtime reports the planted bug or exits cleanly. If the
# runtime never starts, the host can't run this sanitizer: the test is
# skipped, or fails when LHR_REQUIRE_SANITIZERS is set, as it is in CI.
macro(run_bug bug)
  set(started FALSE)
  foreach(attempt RANGE 1 20)
    execute_process(COMMAND ${no_aslr} ${BINARY}/run_bug ${bug}
      RESULT_VARIABLE run_rc OUTPUT_VARIABLE run_out ERROR_VARIABLE run_out)
    # A numeric result is an exit code; anything else names a signal.
    if(NOT run_out MATCHES "unexpected memory mapping" AND
       (run_rc MATCHES "^[0-9]+$" OR run_out MATCHES "Sanitizer"))
      set(started TRUE)
      break()
    endif()
  endforeach()
  if(NOT started)
    if(DEFINED ENV{LHR_REQUIRE_SANITIZERS})
      message(FATAL_ERROR
        "LHR_SANITIZE=${MODE}: the sanitizer runtime never started on this "
        "host (unexpected memory mapping), and LHR_REQUIRE_SANITIZERS is set. "
        "Lower vm.mmap_rnd_bits to 28 or allow setarch -R.\n${run_out}")
    endif()
    # The test's SKIP_REGULAR_EXPRESSION matches this line.
    message(STATUS
      "LHR_SANITIZE=${MODE}: sanitizer runtime can't start on this host "
      "(unexpected memory mapping); skipping")
    return()
  endif()
endmacro()

run_bug(${CASE})
if(run_rc EQUAL 0 OR NOT run_out MATCHES "${EXPECT}")
  message(FATAL_ERROR
    "LHR_SANITIZE=${MODE} didn't report the planted ${CASE} as "
    "\"${EXPECT}\" (exit ${run_rc}):\n${run_out}")
endif()
run_bug(none)
if(NOT run_rc EQUAL 0)
  message(FATAL_ERROR
    "LHR_SANITIZE=${MODE} failed the run with no bug (exit ${run_rc}):\n"
    "${run_out}")
endif()
message(STATUS "LHR_SANITIZE=${MODE} reported ${CASE} and passed the clean run")
