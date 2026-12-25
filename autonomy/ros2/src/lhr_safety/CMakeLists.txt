cmake_minimum_required(VERSION 3.22)
project(lhr_safety CXX)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(lhr_state_estimation REQUIRED)
find_package(lhr_vehicle REQUIRED)
find_package(ackermann_msgs REQUIRED)
find_package(diagnostic_msgs REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(std_msgs REQUIRED)

# The checks, the latch and the glue between them: plain C++.
lhr_add_core(safety_core
  SOURCES src/monitors.cpp src/latch.cpp src/safety_core.cpp)
# Keep GCC from fusing a multiply and an add into one FMA (aarch64 has them),
# so the Jetson and the PCs give the same outputs.
target_compile_options(safety_core PRIVATE -ffp-contract=off)

# The ROS side: topics, QoS and parameters.
lhr_add_shell(safety_shell
  PLUGIN lhr_safety::SafetyShell
  EXECUTABLE safety_node_cpp
  CORE safety_core
  SOURCES src/safety_shell.cpp
  LINK lhr_cpp::publisher_watch lhr_state_estimation::ekf_inputs lhr_vehicle::vehicle
    ${ackermann_msgs_TARGETS} ${diagnostic_msgs_TARGETS} ${nav_msgs_TARGETS}
    ${sensor_msgs_TARGETS} ${std_msgs_TARGETS})

# The same core for the Python tests and the parity harness.
lhr_add_binding(lhr_safety_core
  CORE safety_core
  SOURCES src/binding.cpp)

# The parity adapter (lhr_safety.parity).
ament_python_install_package(${PROJECT_NAME})

if(BUILD_TESTING)
  lhr_add_lint_tests()
  lhr_add_gtest(test_monitors
    SOURCES test/test_monitors.cpp
    LINK safety_core)
  lhr_add_gtest(test_latch
    SOURCES test/test_latch.cpp
    LINK safety_core)
  lhr_add_gtest(test_safety_core
    SOURCES test/test_safety_core.cpp
    LINK safety_core)
  lhr_add_gtest(test_teleop
    SOURCES test/test_teleop.cpp
    LINK safety_core)
  lhr_add_gtest(test_safety_shell
    SOURCES test/test_safety_shell.cpp
    LINK safety_shell)
  find_package(rosgraph_msgs REQUIRED)
  lhr_add_gtest(test_safety_shell_io
    SOURCES test/test_safety_shell_io.cpp
    LINK safety_shell ${rosgraph_msgs_TARGETS})
  find_package(ament_cmake_pytest REQUIRED)
  # The whole folder, so a new test file runs without a CMake change, and
  # from the package source as colcon ran it before: the flake8 and pep257
  # tests lint their working directory, which otherwise is the build folder.
  ament_add_pytest_test(pytest test
    WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} TIMEOUT 900)
endif()

ament_package()
