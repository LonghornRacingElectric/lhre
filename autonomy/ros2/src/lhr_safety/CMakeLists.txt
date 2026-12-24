cmake_minimum_required(VERSION 3.22)
project(lhr_safety CXX)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(lhr_vehicle REQUIRED)
find_package(ackermann_msgs REQUIRED)
find_package(diagnostic_msgs REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(std_msgs REQUIRED)
find_package(visualization_msgs REQUIRED)

# The checks, the latch and the glue between them: plain C++, a port of
# monitors.py, latch.py and safety_core.py (#380).
lhr_add_core(safety_core
  SOURCES src/monitors.cpp src/latch.cpp src/safety_core.cpp)
# Parity with the Python core is exact, so keep GCC from fusing a multiply
# and an add into one FMA (aarch64 has them): Python rounds each step.
target_compile_options(safety_core PRIVATE -ffp-contract=off)

# The ROS side, with the Python node's name, topics, QoS and parameters. The
# executable is the Python one's name plus _cpp; the launch switch picks
# between them (lhr_cpp.impl_switch).
lhr_add_shell(safety_shell
  PLUGIN lhr_safety::SafetyShell
  EXECUTABLE safety_node_cpp
  CORE safety_core
  SOURCES src/safety_shell.cpp
  LINK lhr_vehicle::vehicle
    ${ackermann_msgs_TARGETS} ${diagnostic_msgs_TARGETS} ${nav_msgs_TARGETS}
    ${sensor_msgs_TARGETS} ${std_msgs_TARGETS} ${visualization_msgs_TARGETS})

# The same core for the Python tests and the parity harness.
lhr_add_binding(lhr_safety_core
  CORE safety_core
  SOURCES src/binding.cpp)

# The Python node stays installed and runnable until #382 removes it.
ament_python_install_package(${PROJECT_NAME})
install(PROGRAMS scripts/safety_node.py
  DESTINATION lib/${PROJECT_NAME} RENAME safety_node)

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
