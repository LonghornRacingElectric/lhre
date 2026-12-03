cmake_minimum_required(VERSION 3.22)
project(core_links_ros_transitively CXX)
include(${LHR_CPP_EXTRAS})

# Must fail: the core links a helper library that links ROS.
add_library(helper INTERFACE)
target_link_libraries(helper INTERFACE rclcpp::rclcpp)
lhr_add_core(sneaky SOURCES ${CMAKE_CURRENT_LIST_DIR}/../core.cpp LINK helper)
