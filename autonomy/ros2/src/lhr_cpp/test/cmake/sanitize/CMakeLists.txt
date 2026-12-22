cmake_minimum_required(VERSION 3.22)
project(sanitize_case CXX)
include(${LHR_CPP_EXTRAS})

# Built and run by run_sanitizer_case.cmake with LHR_SANITIZE set; never by
# colcon, so there are no lint tests to require.
set(BUILD_TESTING OFF)
find_package(Threads REQUIRED)
# The bugs live in a core, so they get exactly the flags a node's core gets.
lhr_add_core(bugs
  SOURCES ${CMAKE_CURRENT_LIST_DIR}/bugs.cpp
  INCLUDE_DIR ${CMAKE_CURRENT_LIST_DIR}
  LINK Threads::Threads)
add_executable(run_bug ${CMAKE_CURRENT_LIST_DIR}/main.cpp)
target_link_libraries(run_bug PRIVATE bugs)