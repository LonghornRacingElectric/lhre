cmake_minimum_required(VERSION 3.22)
project(lhr_mission_manager CXX)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(std_msgs REQUIRED)
find_package(visualization_msgs REQUIRED)

# The mission manager and the skidpad planner use the same lap counter.
lhr_add_core(skidpad_laps SOURCES src/skidpad_laps.cpp)
target_compile_options(skidpad_laps PRIVATE -ffp-contract=off)
target_include_directories(skidpad_laps PUBLIC $<INSTALL_INTERFACE:include/${PROJECT_NAME}>)
install(FILES include/lhr_mission_manager/skidpad_laps.hpp
  DESTINATION include/${PROJECT_NAME}/lhr_mission_manager)
install(TARGETS skidpad_laps EXPORT ${PROJECT_NAME}Targets ARCHIVE DESTINATION lib)
ament_export_targets(${PROJECT_NAME}Targets)

lhr_add_core(mission_core
  SOURCES src/autocross_lap.cpp src/mission_core.cpp src/start_cones.cpp
  LINK skidpad_laps)
# Keep GCC from fusing a multiply and an add into one FMA (aarch64 has them),
# so the Jetson and the PCs give the same outputs.
target_compile_options(mission_core PRIVATE -ffp-contract=off)

# The ROS side: topics, QoS and parameters.
lhr_add_shell(mission_shell
  PLUGIN lhr_mission_manager::MissionShell
  EXECUTABLE mission_manager_cpp
  CORE mission_core
  SOURCES src/mission_shell.cpp
  LINK lhr_cpp::publisher_watch
    ${geometry_msgs_TARGETS} ${nav_msgs_TARGETS} ${std_msgs_TARGETS}
    ${visualization_msgs_TARGETS})

# The same core for the Python tests and the parity harness.
lhr_add_binding(lhr_mission_manager_core
  CORE mission_core
  SOURCES src/binding.cpp)

# The parity adapter (lhr_mission_manager.parity) and the mission_command tool.
ament_python_install_package(${PROJECT_NAME})
install(PROGRAMS scripts/mission_command.py
  DESTINATION lib/${PROJECT_NAME} RENAME mission_command)

if(BUILD_TESTING)
  lhr_add_lint_tests()
  lhr_add_gtest(test_skidpad_laps
    SOURCES test/test_skidpad_laps.cpp
    LINK mission_core)
  lhr_add_gtest(test_autocross_lap
    SOURCES test/test_autocross_lap.cpp
    LINK mission_core)
  lhr_add_gtest(test_start_cones
    SOURCES test/test_start_cones.cpp
    LINK mission_core)
  lhr_add_gtest(test_mission_core
    SOURCES test/test_mission_core.cpp
    LINK mission_core)
  lhr_add_gtest(test_drive_guards
    SOURCES test/test_drive_guards.cpp
    LINK mission_core)
  lhr_add_gtest(test_teleop_mission
    SOURCES test/test_teleop_mission.cpp
    LINK mission_core)
  lhr_add_gtest(test_inspection_mission
    SOURCES test/test_inspection_mission.cpp
    LINK mission_core)
  lhr_add_gtest(test_shutdown_circuit
    SOURCES test/test_shutdown_circuit.cpp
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
