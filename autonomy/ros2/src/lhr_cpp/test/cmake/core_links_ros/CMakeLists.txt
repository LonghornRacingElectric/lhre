cmake_minimum_required(VERSION 3.22)
project(core_links_ros CXX)
include(${LHR_CPP_EXTRAS})

# Must fail: ROS passed straight to the core.
lhr_add_core(bad SOURCES ${CMAKE_CURRENT_LIST_DIR}/../core.cpp LINK rclcpp::rclcpp)
