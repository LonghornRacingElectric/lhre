cmake_minimum_required(VERSION 3.22)
project(lhr_track_builder)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)

# CMake instead of setup.py so the C++ core and shell of this package's node
# can live here too (ADR-020). The Python node stays installed and runnable
# until its port replaces it.
ament_python_install_package(${PROJECT_NAME})
install(PROGRAMS scripts/skidpad_planner.py
  DESTINATION lib/${PROJECT_NAME} RENAME skidpad_planner)
install(PROGRAMS scripts/track_builder.py
  DESTINATION lib/${PROJECT_NAME} RENAME track_builder)

if(BUILD_TESTING)
  find_package(ament_cmake_pytest REQUIRED)
  # The whole folder, so a new test file runs without a CMake change, and
  # from the package source as colcon ran it before: the flake8 and pep257
  # tests lint their working directory, which otherwise is the build folder.
  ament_add_pytest_test(pytest test
    WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} TIMEOUT 900)
endif()

ament_package()
