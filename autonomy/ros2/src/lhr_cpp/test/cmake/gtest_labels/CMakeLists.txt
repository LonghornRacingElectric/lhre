cmake_minimum_required(VERSION 3.22)
project(gtest_labels CXX)
include(${LHR_CPP_EXTRAS})

# Which gtests lhr_add_gtest labels "core", the ones sanitize.sh runs under
# TSan: only those that reach no ROS. Linking an imported ROS target directly
# must count, as must linking a target that links one. Configure-only, with no
# core, so there are no lint tests to require.
enable_testing()
set(BUILD_TESTING ON)
set(test_source ${CMAKE_CURRENT_LIST_DIR}/../core.cpp)
add_library(uses_ros STATIC ${test_source})
target_link_libraries(uses_ros PUBLIC rclcpp::rclcpp)
lhr_add_gtest(plain SOURCES ${test_source})
lhr_add_gtest(direct_ros SOURCES ${test_source} LINK rclcpp::rclcpp)
lhr_add_gtest(indirect_ros SOURCES ${test_source} LINK uses_ros)
foreach(test plain direct_ros indirect_ros)
  get_property(labels TEST ${test} PROPERTY LABELS)
  if("core" IN_LIST labels)
    message(STATUS "gtest ${test}: core")
  else()
    message(STATUS "gtest ${test}: not core")
  endif()
endforeach()
