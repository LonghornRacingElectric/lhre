cmake_minimum_required(VERSION 3.22)
project(core_links_ros_later CXX)
include(${LHR_CPP_EXTRAS})

# Must fail: ROS linked after lhr_add_core(), caught when the directory ends.
lhr_add_core(sneaky SOURCES ${CMAKE_CURRENT_LIST_DIR}/../core.cpp)
target_link_libraries(sneaky PRIVATE rclcpp::rclcpp)
