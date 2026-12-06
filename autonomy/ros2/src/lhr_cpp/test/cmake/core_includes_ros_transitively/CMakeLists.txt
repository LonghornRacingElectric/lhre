cmake_minimum_required(VERSION 3.22)
project(core_includes_ros_transitively CXX)
include(${LHR_CPP_EXTRAS})

# Must fail: the core links a header-only helper that exports ROS include
# paths, the way a ROS package with an unfamiliar name would.
get_target_property(_ros_includes rclcpp::rclcpp INTERFACE_INCLUDE_DIRECTORIES)
add_library(helper INTERFACE)
set_target_properties(helper PROPERTIES INTERFACE_INCLUDE_DIRECTORIES "${_ros_includes}")
lhr_add_core(sneaky SOURCES ${CMAKE_CURRENT_LIST_DIR}/../core.cpp LINK helper)
