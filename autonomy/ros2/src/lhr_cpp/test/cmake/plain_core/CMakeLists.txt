cmake_minimum_required(VERSION 3.22)
project(plain_core CXX)
include(${LHR_CPP_EXTRAS})

# Must pass: a core with non-ROS dependencies, so the failures above are the
# rule and not a broken environment, and the transitive walk doesn't flag
# ordinary libraries.
# Configure-only, so there are no lint tests to require.
set(BUILD_TESTING OFF)
find_package(Eigen3 REQUIRED NO_MODULE)
add_library(helper INTERFACE)
target_link_libraries(helper INTERFACE Eigen3::Eigen)
lhr_add_core(ok SOURCES ${CMAKE_CURRENT_LIST_DIR}/../core.cpp LINK helper)
