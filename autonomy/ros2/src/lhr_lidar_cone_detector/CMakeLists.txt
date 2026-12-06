cmake_minimum_required(VERSION 3.22)
project(lhr_lidar_cone_detector CXX)
find_package(ament_cmake REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(lhr_perception_common REQUIRED)
find_package(lhr_vehicle REQUIRED)
find_package(Eigen3 3.4 REQUIRED NO_MODULE)
foreach(dep geometry_msgs nav_msgs sensor_msgs visualization_msgs tf2 tf2_ros)
  find_package(${dep} REQUIRED)
endforeach()
lhr_add_core(detector_core SOURCES src/detector.cpp
  LINK Eigen3::Eigen lhr_perception_common::perception_common_core)
target_compile_options(detector_core PRIVATE -ffp-contract=off)
lhr_add_shell(detector_shell PLUGIN lhr_lidar_cone_detector::DetectorShell
  EXECUTABLE lidar_cone_detector_cpp CORE detector_core SOURCES src/detector_shell.cpp
  LINK lhr_vehicle::vehicle ${geometry_msgs_TARGETS} ${nav_msgs_TARGETS}
    ${sensor_msgs_TARGETS} ${visualization_msgs_TARGETS} tf2::tf2 tf2_ros::tf2_ros)
if(BUILD_TESTING)
  lhr_add_lint_tests()
  lhr_add_gtest(test_detector_core SOURCES test/test_detector_core.cpp LINK detector_core)
  lhr_add_gtest(test_detector_shell SOURCES test/test_detector_shell.cpp LINK detector_shell)
endif()
ament_package()
