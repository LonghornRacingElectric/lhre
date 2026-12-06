cmake_minimum_required(VERSION 3.22)
project(lhr_cpp_example CXX)

find_package(ament_cmake REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(Eigen3 3.4 REQUIRED NO_MODULE)
find_package(sensor_msgs REQUIRED)
find_package(std_msgs REQUIRED)

# The logic: plain C++ and Eigen. lhr_add_core refuses ROS here.
lhr_add_core(range_count_core
  SOURCES src/range_count.cpp
  LINK Eigen3::Eigen)

# The ROS side. A real port keeps the Python node's node name, topics and
# parameter names, and names the executable <python executable>_cpp.
lhr_add_shell(range_count_shell
  PLUGIN lhr_cpp_example::RangeCountShell
  EXECUTABLE range_count_cpp
  CORE range_count_core
  SOURCES src/range_count_shell.cpp
  LINK ${sensor_msgs_TARGETS} ${std_msgs_TARGETS})

# The same core for Python tests and tools.
lhr_add_binding(lhr_cpp_example_core
  CORE range_count_core
  SOURCES src/binding.cpp)

# The Python node the port replaces, its parity adapter and a launch file
# with the switch between the two. A real port's package already has the
# Python node; a new one keeps it where it was until #382.
find_package(ament_cmake_python REQUIRED)
ament_python_install_package(${PROJECT_NAME})
install(PROGRAMS scripts/range_count.py
  DESTINATION lib/${PROJECT_NAME} RENAME range_count)
install(DIRECTORY launch DESTINATION share/${PROJECT_NAME})

if(BUILD_TESTING)
  # clang-format and clang-tidy; configure fails if a package with a core
  # leaves this out.
  lhr_add_lint_tests()
  lhr_add_gtest(test_range_count
    SOURCES test/test_range_count.cpp
    LINK range_count_core)
  lhr_add_gtest(test_range_count_shell
    SOURCES test/test_range_count_shell.cpp
    LINK range_count_shell)
  find_package(ament_cmake_pytest REQUIRED)
  # From the package source: the flake8 and pep257 tests lint their working
  # directory, which otherwise is the build folder.
  ament_add_pytest_test(pytest test
    WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} TIMEOUT 300)
endif()

ament_package()
