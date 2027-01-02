# Configures test/cmake/shell_threads for one CASE and runs the
# <CASE>_shell_threads test lhr_add_shell registered there, the way a port's
# colcon test runs it. Called by the shell_threads_* tests in CMakeLists.txt
# with CASE, PASS (TRUE or FALSE), EXPECT (a regex its output must match),
# SOURCE, BINARY, PREFIX_FILE, EXTRAS and CTEST.

execute_process(
  COMMAND ${CMAKE_COMMAND} -C ${PREFIX_FILE} -DLHR_CPP_EXTRAS=${EXTRAS}
    -DCASE=${CASE} -S ${SOURCE} -B ${BINARY}
  RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE out)
if(rc)
  message(FATAL_ERROR "configuring the ${CASE} shell failed:\n${out}")
endif()
execute_process(
  COMMAND ${CTEST} --test-dir ${BINARY} -R "^${CASE}_shell_threads$"
    --output-on-failure -V
  RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE out)
# A filter that matches nothing passes, so count what ran. CMake 4.5 leaves out
# "0 tests failed".
if(NOT out MATCHES "tests passed(, [01] tests failed)? out of 1\n")
  message(FATAL_ERROR "lhr_add_shell registered no ${CASE}_shell_threads test:\n${out}")
endif()
if(PASS AND rc)
  message(FATAL_ERROR "the ${CASE} shell should pass the check:\n${out}")
endif()
if(NOT PASS AND NOT rc)
  message(FATAL_ERROR "the ${CASE} shell should fail the check:\n${out}")
endif()
if(NOT out MATCHES "${EXPECT}")
  message(FATAL_ERROR "the ${CASE} shell's output doesn't match \"${EXPECT}\":\n${out}")
endif()
message(STATUS "the ${CASE} shell's check came out as expected")
