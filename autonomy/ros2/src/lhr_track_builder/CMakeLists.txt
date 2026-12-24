cmake_minimum_required(VERSION 3.22)
project(lhr_track_builder CXX)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(Qhull REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(visualization_msgs REQUIRED)

lhr_add_core(track_builder_core
  SOURCES src/track_builder.cpp src/delaunay.cpp src/assignment.cpp
  LINK Qhull::qhull_r)
lhr_add_shell(track_builder_shell
  PLUGIN lhr_track_builder::TrackBuilderShell
  EXECUTABLE track_builder_cpp
  CORE track_builder_core
  SOURCES src/track_builder_shell.cpp
  LINK ${geometry_msgs_TARGETS} ${nav_msgs_TARGETS} ${visualization_msgs_TARGETS})
# Match the scalar rounding of Python on architectures with fused operations.
target_compile_options(track_builder_core PRIVATE -ffp-contract=off)
target_compile_options(track_builder_shell PRIVATE -ffp-contract=off)

lhr_add_binding(lhr_track_builder_core CORE track_builder_core SOURCES src/binding.cpp)

# The Python nodes stay installed for comparison with their C++ ports.
ament_python_install_package(${PROJECT_NAME})
install(PROGRAMS scripts/skidpad_planner.py
  DESTINATION lib/${PROJECT_NAME} RENAME skidpad_planner)
install(PROGRAMS scripts/track_builder.py
  DESTINATION lib/${PROJECT_NAME} RENAME track_builder)

if(BUILD_TESTING)
  find_package(rosgraph_msgs REQUIRED)
  lhr_add_lint_tests()
  lhr_add_gtest(test_track_builder_core SOURCES test/test_track_builder_core.cpp
    LINK track_builder_core)
  lhr_add_gtest(test_track_builder_shell SOURCES test/test_track_builder_shell.cpp
    LINK track_builder_shell ${rosgraph_msgs_TARGETS})
  find_package(ament_cmake_pytest REQUIRED)
  # The whole folder, so a new test file runs without a CMake change, and
  # from the package source as colcon ran it before: the flake8 and pep257
  # tests lint their working directory, which otherwise is the build folder.
  ament_add_pytest_test(pytest test
    WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} TIMEOUT 900)
endif()

ament_package()
