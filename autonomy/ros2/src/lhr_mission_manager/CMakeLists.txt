cmake_minimum_required(VERSION 3.22)
project(lhr_mission_manager CXX)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(std_msgs REQUIRED)

# The state machine and the skidpad lap count: plain C++, a port of
# mission_core.py and of skidpad_geometry's SkidpadLaps (#379).
lhr_add_core(mission_core
  SOURCES src/skidpad_laps.cpp src/mission_core.cpp)
# Parity with the Python core is exact, so keep GCC from fusing a multiply
# and an add into one FMA (aarch64 has them): Python rounds each step.
target_compile_options(mission_core PRIVATE -ffp-contract=off)

# The ROS side, with the Python node's name, topics, QoS and parameters. The
# executable is the Python one's name plus _cpp; the launch switch picks
# between them (lhr_cpp.impl_switch).
lhr_add_shell(mission_shell
  PLUGIN lhr_mission_manager::MissionShell
  EXECUTABLE mission_manager_cpp
  CORE mission_core
  SOURCES src/mission_shell.cpp
  LINK ${geometry_msgs_TARGETS} ${nav_msgs_TARGETS} ${std_msgs_TARGETS})

# The same core for the Python tests and the parity harness.
lhr_add_binding(lhr_mission_manager_core
  CORE mission_core
  SOURCES src/binding.cpp)

# The Python node stays installed and runnable until #382 removes it.
ament_python_install_package(${PROJECT_NAME})
install(PROGRAMS scripts/mission_manager.py
  DESTINATION lib/${PROJECT_NAME} RENAME mission_manager)

if(BUILD_TESTING)
  lhr_add_lint_tests()
  lhr_add_gtest(test_skidpad_laps
    SOURCES test/test_skidpad_laps.cpp
    LINK mission_core)
  lhr_add_gtest(test_mission_core
    SOURCES test/test_mission_core.cpp
    LINK mission_core)
  lhr_add_gtest(test_mission_shell
    SOURCES test/test_mission_shell.cpp
    LINK mission_shell)
  find_package(ament_cmake_pytest REQUIRED)
  # The whole folder, so a new test file runs without a CMake change, and
  # from the package source as colcon ran it before: the flake8 and pep257
  # tests lint their working directory, which otherwise is the build folder.
  ament_add_pytest_test(pytest test
    WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} TIMEOUT 900)
endif()

ament_package()
