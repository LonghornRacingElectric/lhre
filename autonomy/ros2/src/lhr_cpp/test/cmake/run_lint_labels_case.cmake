# Configures test/cmake/lint_labels and runs its tests the two ways CI does:
# the autonomy job leaves out the clang_tidy label, and the clang-tidy job
# runs that label alone (tools/ci/README.md). Called by the lint_labels test
# in CMakeLists.txt with SOURCE, BINARY, PREFIX_FILE, EXTRAS and CTEST.

execute_process(
  COMMAND ${CMAKE_COMMAND} -C ${PREFIX_FILE} -DLHR_CPP_EXTRAS=${EXTRAS}
    -S ${SOURCE} -B ${BINARY}
  RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE out)
if(rc)
  message(FATAL_ERROR "configuring the lint case failed:\n${out}")
endif()

# The autonomy job's selection: clang_format stays, clang_tidy goes.
execute_process(
  COMMAND ${CTEST} --test-dir ${BINARY} -N -LE clang_tidy
  OUTPUT_VARIABLE out ERROR_VARIABLE out)
if(NOT out MATCHES "Test +#[0-9]+: clang_format\n" OR NOT out MATCHES "Total Tests: 1\n")
  message(FATAL_ERROR "-LE clang_tidy must select clang_format alone:\n${out}")
endif()

# The clang-tidy job's selection: clang_tidy alone, which the finding fails.
execute_process(
  COMMAND ${CTEST} --test-dir ${BINARY} -L clang_tidy --output-on-failure
  RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE out)
# colcon test-result reads every result file in the build folder, so this
# planted failure would fail the job's report step.
file(REMOVE_RECURSE ${BINARY}/test_results)
# A filter that matches nothing passes, so count what ran.
if(NOT out MATCHES "Test +#[0-9]+: clang_tidy " OR NOT out MATCHES "1 tests failed out of 1\n")
  message(FATAL_ERROR "-L clang_tidy must run clang_tidy alone, and fail it:\n${out}")
endif()
if(NOT rc OR NOT out MATCHES "modernize-use-nullptr")
  message(FATAL_ERROR "the clang_tidy test must fail on the planted finding:\n${out}")
endif()
message(STATUS "the clang_tidy label selects the clang-tidy test, and a finding fails it")
