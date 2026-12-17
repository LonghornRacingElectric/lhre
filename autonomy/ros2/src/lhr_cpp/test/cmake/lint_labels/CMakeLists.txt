cmake_minimum_required(VERSION 3.22)
project(lint_labels CXX)
include(${LHR_CPP_EXTRAS})

# A core with one clang-tidy finding, and its lint tests.
# run_lint_labels_case.cmake configures this and runs its tests the two ways
# CI does; nothing is built.
set(BUILD_TESTING ON)
enable_testing()
lhr_add_core(planted SOURCES planted.cpp)
lhr_add_lint_tests()
