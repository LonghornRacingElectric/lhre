cmake_minimum_required(VERSION 3.22)
project(lhr_camera_lidar_fusion CXX)
find_package(ament_cmake REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(lhr_perception_common REQUIRED)
find_package(Eigen3 3.4 REQUIRED NO_MODULE)
foreach(dep builtin_interfaces geometry_msgs sensor_msgs std_msgs visualization_msgs tf2 tf2_ros)
  find_package(${dep} REQUIRED)
endforeach()
# The queues, the votes and the projection: plain C++.
lhr_add_core(fusion_core SOURCES src/geometry.cpp src/fusion.cpp
  LINK Eigen3::Eigen lhr_perception_common::perception_common_core)
# Keep GCC from fusing a multiply and an add into one FMA (aarch64 has them),
# so the Jetson and the PCs give the same outputs.
target_compile_options(fusion_core PRIVATE -ffp-contract=off)
# The ROS side: topics, QoS, TF and parameters.
lhr_add_shell(fusion_shell PLUGIN lhr_camera_lidar_fusion::FusionShell
  EXECUTABLE camera_lidar_fusion_cpp CORE fusion_core SOURCES src/fusion_shell.cpp
  LINK ${builtin_interfaces_TARGETS} ${geometry_msgs_TARGETS} ${sensor_msgs_TARGETS}
    ${std_msgs_TARGETS} ${visualization_msgs_TARGETS} tf2::tf2 tf2_ros::tf2_ros)
# The same core for the Python tests, the defaults module and the parity harness.
lhr_add_binding(lhr_camera_lidar_fusion_core CORE fusion_core SOURCES src/binding.cpp)
# The parameter defaults (defaults.py) and the parity adapter (parity.py).
find_package(ament_cmake_python REQUIRED)
ament_python_install_package(${PROJECT_NAME})
install(FILES parity_tolerances.yaml DESTINATION share/${PROJECT_NAME})
if(BUILD_TESTING)
  lhr_add_lint_tests()
  find_package(ament_cmake_pytest REQUIRED)
  ament_add_pytest_test(pytest test WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} TIMEOUT 600)
  lhr_add_gtest(test_geometry SOURCES test/test_geometry.cpp LINK fusion_core)
  lhr_add_gtest(test_striped_cones SOURCES test/test_striped_cones.cpp LINK fusion_core)
  lhr_add_gtest(test_fusion_core SOURCES test/test_fusion_core.cpp LINK fusion_core)
  lhr_add_gtest(test_fusion_shell SOURCES test/test_fusion_shell.cpp LINK fusion_shell)
endif()
ament_package()
