cmake_minimum_required(VERSION 3.22)
project(lhr_state_estimation CXX)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
find_package(Eigen3 REQUIRED NO_MODULE)
find_package(geometry_msgs REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(lhr_vehicle REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(tf2_ros REQUIRED)

# What the EKF takes from a sensor message. safety_node uses the same library.
lhr_add_core(ekf_inputs SOURCES src/inputs.cpp)
target_include_directories(ekf_inputs PUBLIC $<INSTALL_INTERFACE:include/${PROJECT_NAME}>)
install(FILES include/lhr_state_estimation/inputs.hpp
  DESTINATION include/${PROJECT_NAME}/lhr_state_estimation)
install(TARGETS ekf_inputs EXPORT ${PROJECT_NAME}Targets ARCHIVE DESTINATION lib)
ament_export_targets(${PROJECT_NAME}Targets)

lhr_add_core(ekf_core SOURCES src/ekf.cpp LINK ekf_inputs Eigen3::Eigen)

lhr_add_shell(ekf_shell
  PLUGIN lhr_state_estimation::EkfShell
  EXECUTABLE ekf_node_cpp
  CORE ekf_core
  SOURCES src/ekf_shell.cpp
  LINK ${geometry_msgs_TARGETS} ${nav_msgs_TARGETS} ${sensor_msgs_TARGETS}
    lhr_vehicle::vehicle tf2_ros::tf2_ros)

# Keep GCC from fusing a multiply and an add into one FMA (aarch64 has them),
# so the Jetson and the PCs give the same outputs.
target_compile_options(ekf_inputs PRIVATE -ffp-contract=off)
target_compile_options(ekf_core PRIVATE -ffp-contract=off)
target_compile_options(ekf_shell PRIVATE -ffp-contract=off)

lhr_add_binding(lhr_state_estimation_core CORE ekf_core SOURCES src/binding.cpp)

# The parity adapter (lhr_state_estimation.parity).
ament_python_install_package(${PROJECT_NAME})
install(FILES config/ekf_parity_tolerances.yaml DESTINATION share/${PROJECT_NAME}/config)

if(BUILD_TESTING)
  find_package(rosgraph_msgs REQUIRED)
  find_package(tf2_msgs REQUIRED)
  lhr_add_lint_tests()
  lhr_add_gtest(test_inputs SOURCES test/test_inputs.cpp LINK ekf_core)
  lhr_add_gtest(test_ekf_core SOURCES test/test_ekf_core.cpp LINK ekf_core)
  lhr_add_gtest(test_ekf_shell SOURCES test/test_ekf_shell.cpp
    LINK ekf_shell ${rosgraph_msgs_TARGETS} ${tf2_msgs_TARGETS})
  find_package(ament_cmake_pytest REQUIRED)
  # The whole folder, so a new test file runs without a CMake change, and
  # from the package source as colcon ran it before: the flake8 and pep257
  # tests lint their working directory, which otherwise is the build folder.
  ament_add_pytest_test(pytest test
    WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} TIMEOUT 900)
endif()

ament_package()
