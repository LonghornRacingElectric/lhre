cmake_minimum_required(VERSION 3.22)
project(lhr_skidpad_planner CXX)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(lhr_mission_manager REQUIRED)
find_package(Eigen3 3.4 REQUIRED NO_MODULE)
find_package(lhr_vehicle REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(std_msgs REQUIRED)
find_package(visualization_msgs REQUIRED)

# The fit, the route and the planner around them: plain C++.
lhr_add_core(skidpad_planner_core
  SOURCES src/skidpad_route.cpp src/skidpad_fit.cpp src/skidpad_core.cpp
  LINK lhr_mission_manager::skidpad_laps Eigen3::Eigen)
# Keep GCC from fusing a multiply and an add into one FMA (aarch64 has them),
# so the Jetson and the PCs give the same outputs.
target_compile_options(skidpad_planner_core PRIVATE -ffp-contract=off)

# The ROS side: topics, QoS and parameters.
lhr_add_shell(skidpad_shell
  PLUGIN lhr_skidpad_planner::SkidpadShell
  EXECUTABLE skidpad_planner_cpp
  CORE skidpad_planner_core
  SOURCES src/skidpad_shell.cpp
  LINK lhr_vehicle::vehicle ${geometry_msgs_TARGETS} ${nav_msgs_TARGETS}
    ${std_msgs_TARGETS} ${visualization_msgs_TARGETS})
target_compile_options(skidpad_shell PRIVATE -ffp-contract=off)

lhr_add_binding(lhr_skidpad_planner_core
  CORE skidpad_planner_core SOURCES src/binding.cpp)

# The parity adapter and the defaults that the Gazebo launch file reads.
ament_python_install_package(${PROJECT_NAME})
install(FILES tolerances.yaml DESTINATION share/${PROJECT_NAME})

if(BUILD_TESTING)
  lhr_add_lint_tests()
  lhr_add_gtest(test_skidpad_route
    SOURCES test/test_skidpad_route.cpp
    LINK skidpad_planner_core)
  lhr_add_gtest(test_skidpad_fit
    SOURCES test/test_skidpad_fit.cpp
    LINK skidpad_planner_core)
  lhr_add_gtest(test_skidpad_core
    SOURCES test/test_skidpad_core.cpp
    LINK skidpad_planner_core)
  lhr_add_gtest(test_skidpad_shell
    SOURCES test/test_skidpad_shell.cpp
    LINK skidpad_shell)
  find_package(ament_cmake_pytest REQUIRED)
  ament_add_pytest_test(pytest test
    WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} TIMEOUT 300)
endif()

ament_package()
