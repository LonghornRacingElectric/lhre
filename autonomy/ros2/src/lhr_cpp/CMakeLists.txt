cmake_minimum_required(VERSION 3.22)
project(lhr_cpp NONE)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)

# The launch switch (lhr_cpp.impl_switch).
ament_python_install_package(${PROJECT_NAME})

if(BUILD_TESTING)
  find_package(ament_cmake_pytest REQUIRED)
  # From the package source: the flake8 and pep257 tests lint their working
  # directory, which otherwise is the build folder.
  ament_add_pytest_test(pytest test
    WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} TIMEOUT 300)

  # The core rule is only worth having if it rejects violations, so each case
  # configures a small project and must fail with the rule's message.
  string(REPLACE ":" ";" _prefix "$ENV{AMENT_PREFIX_PATH}")
  set(_cases ${CMAKE_CURRENT_BINARY_DIR}/cmake_cases)
  file(WRITE ${_cases}/prefix.cmake
    "set(CMAKE_PREFIX_PATH \"${_prefix}\" CACHE STRING \"\")\n")
  set(_failing core_links_ros core_links_ros_later core_includes_ros
    core_links_ros_transitively core_includes_ros_transitively)
  foreach(case ${_failing} plain_core)
    add_test(NAME cmake_${case}
      COMMAND ${CMAKE_COMMAND}
        -C ${_cases}/prefix.cmake
        -DLHR_CPP_EXTRAS=${CMAKE_CURRENT_SOURCE_DIR}/cmake/lhr_cpp-extras.cmake
        -S ${CMAKE_CURRENT_SOURCE_DIR}/test/cmake/${case}
        -B ${_cases}/${case})
  endforeach()
  foreach(case ${_failing})
    set_tests_properties(cmake_${case} PROPERTIES
      PASS_REGULAR_EXPRESSION "a core must not")
  endforeach()
  # The transitive cases must name the helper that carried ROS in.
  foreach(case core_links_ros_transitively core_includes_ros_transitively)
    set_tests_properties(cmake_${case} PROPERTIES
      PASS_REGULAR_EXPRESSION "a core must not [a-z]+ ROS, but helper")
  endforeach()
  set_tests_properties(cmake_plain_core PROPERTIES
    FAIL_REGULAR_EXPRESSION "a core must not")
endif()

ament_package(CONFIG_EXTRAS cmake/lhr_cpp-extras.cmake)
