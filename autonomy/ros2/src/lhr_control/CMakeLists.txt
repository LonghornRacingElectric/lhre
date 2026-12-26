cmake_minimum_required(VERSION 3.22)
project(lhr_control CXX)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
find_package(ackermann_msgs REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(lhr_vehicle REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(std_msgs REQUIRED)
find_package(visualization_msgs REQUIRED)

lhr_add_core(pursuit_core SOURCES src/pursuit.cpp)

lhr_add_shell(pursuit_shell
  PLUGIN lhr_control::PursuitShell
  EXECUTABLE pursuit_node_cpp
  CORE pursuit_core
  SOURCES src/pursuit_shell.cpp
  LINK ${ackermann_msgs_TARGETS} ${nav_msgs_TARGETS} ${std_msgs_TARGETS}
    ${visualization_msgs_TARGETS} lhr_vehicle::vehicle)

# Keep GCC from fusing a multiply and an add into one FMA (aarch64 has them),
# so the Jetson and the PCs give the same outputs.
target_compile_options(pursuit_core PRIVATE -ffp-contract=off)
target_compile_options(pursuit_shell PRIVATE -ffp-contract=off)

lhr_add_binding(lhr_control_core CORE pursuit_core SOURCES src/binding.cpp)

# The parity adapter (lhr_control.parity).
ament_python_install_package(${PROJECT_NAME})
install(FILES config/pursuit_parity_tolerances.yaml DESTINATION share/${PROJECT_NAME}/config)

if(BUILD_TESTING)
  find_package(rosgraph_msgs REQUIRED)
  lhr_add_lint_tests()
  lhr_add_gtest(test_pursuit_core SOURCES test/test_pursuit_core.cpp LINK pursuit_core)
  lhr_add_gtest(test_path_end SOURCES test/test_path_end.cpp LINK pursuit_core)
  lhr_add_gtest(test_speed_plan SOURCES test/test_speed_plan.cpp LINK pursuit_core)
  lhr_add_gtest(test_measured_speed SOURCES test/test_measured_speed.cpp LINK pursuit_core)
  lhr_add_gtest(test_start_hold SOURCES test/test_start_hold.cpp LINK pursuit_core)
  lhr_add_gtest(test_teleop SOURCES test/test_teleop.cpp LINK pursuit_core)
  lhr_add_gtest(test_inspection SOURCES test/test_inspection.cpp LINK pursuit_core)
  lhr_add_gtest(test_path_gap SOURCES test/test_path_gap.cpp LINK pursuit_core)
  lhr_add_gtest(
    test_mission_timeout SOURCES test/test_mission_timeout.cpp LINK pursuit_core)
  lhr_add_gtest(test_pursuit_shell SOURCES test/test_pursuit_shell.cpp
    LINK pursuit_shell ${rosgraph_msgs_TARGETS})
  find_package(ament_cmake_pytest REQUIRED)
  # The whole folder, so a new test file runs without a CMake change, and
  # from the package source as colcon ran it before: the flake8 and pep257
  # tests lint their working directory, which otherwise is the build folder.
  ament_add_pytest_test(pytest test
    WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} TIMEOUT 900)
endif()

ament_package()
