cmake_minimum_required(VERSION 3.22)
project(core_without_lint CXX)
include(${LHR_CPP_EXTRAS})

# Must fail: a package that builds tests declares a core but skips the lint
# tests.
set(BUILD_TESTING ON)
lhr_add_core(unlinted SOURCES ${CMAKE_CURRENT_LIST_DIR}/../core.cpp)
