cmake_minimum_required(VERSION 3.22)
project(build_type CXX)
include(${LHR_CPP_EXTRAS})

# Prints the build type the helpers leave: RelWithDebInfo when none was
# given, the given one otherwise. Configure-only.
set(BUILD_TESTING OFF)
message(STATUS "build type after lhr_cpp: ${CMAKE_BUILD_TYPE}")
