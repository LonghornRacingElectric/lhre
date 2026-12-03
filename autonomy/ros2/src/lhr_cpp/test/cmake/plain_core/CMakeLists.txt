cmake_minimum_required(VERSION 3.22)
project(plain_core CXX)
include(${LHR_CPP_EXTRAS})

# Must pass: a core with no ROS, so the failures above are the rule and
# not a broken environment.
lhr_add_core(ok SOURCES ${CMAKE_CURRENT_LIST_DIR}/../core.cpp)
