cmake_minimum_required(VERSION 3.22)
project(lhr_teleop CXX)

find_package(ament_cmake REQUIRED)
find_package(ackermann_msgs REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(lhr_vehicle REQUIRED)
find_package(std_msgs REQUIRED)

lhr_add_core(teleop_core SOURCES src/teleop.cpp)

lhr_add_shell(teleop_shell
  PLUGIN lhr_teleop::TeleopShell
  EXECUTABLE teleop_bridge_cpp
  CORE teleop_core
  SOURCES src/teleop_shell.cpp
  LINK ${ackermann_msgs_TARGETS} ${std_msgs_TARGETS} lhr_cpp::publisher_watch lhr_vehicle::vehicle)

if(BUILD_TESTING)
  lhr_add_lint_tests()
  lhr_add_gtest(test_teleop SOURCES test/test_teleop.cpp LINK teleop_core)
  lhr_add_gtest(test_teleop_shell SOURCES test/test_teleop_shell.cpp LINK teleop_shell)
endif()

ament_package()
