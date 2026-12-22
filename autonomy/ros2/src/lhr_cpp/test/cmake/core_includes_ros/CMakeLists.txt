cmake_minimum_required(VERSION 3.22)
project(core_includes_ros CXX)
include(${LHR_CPP_EXTRAS})

# Must fail: ROS headers put on the core's include path by hand.
lhr_add_core(sneaky SOURCES ${CMAKE_CURRENT_LIST_DIR}/../core.cpp)
get_target_property(_ros_includes rclcpp::rclcpp INTERFACE_INCLUDE_DIRECTORIES)
target_include_directories(sneaky PRIVATE ${_ros_includes})
