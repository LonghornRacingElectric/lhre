cmake_minimum_required(VERSION 3.22)
project(shell_threads CXX)
include(${LHR_CPP_EXTRAS})

# One shell per CASE (clean, thread, string, group, executor), around a core that
# starts a thread. run_shell_threads_case.cmake configures this and runs the
# <CASE>_shell_threads test lhr_add_shell registers; nothing is built.
set(BUILD_TESTING ON)
enable_testing()
add_library(core STATIC core.cpp)
lhr_add_shell(${CASE}_shell
  PLUGIN fixture::Shell
  EXECUTABLE ${CASE}_shell_node
  CORE core
  SOURCES ${CASE}_shell.cpp)
