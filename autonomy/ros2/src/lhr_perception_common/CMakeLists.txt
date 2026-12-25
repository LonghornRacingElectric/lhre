cmake_minimum_required(VERSION 3.22)
project(lhr_perception_common CXX)

find_package(ament_cmake REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(Eigen3 3.4 REQUIRED NO_MODULE)
find_package(Qhull REQUIRED)
find_package(OpenCV REQUIRED COMPONENTS core imgproc)

# Cone map, side labels, colors and rigid transforms: plain C++.
lhr_add_core(perception_common_core
  SOURCES src/perception.cpp src/cone_color.cpp src/transforms.cpp
  LINK Eigen3::Eigen Qhull::qhull_r opencv_core opencv_imgproc)
# Keep GCC from fusing a multiply and an add into one FMA (aarch64 has them),
# so the Jetson and the PCs give the same outputs.
target_compile_options(perception_common_core PRIVATE -ffp-contract=off)
target_include_directories(perception_common_core PUBLIC
  $<INSTALL_INTERFACE:include/${PROJECT_NAME}>)
install(DIRECTORY include/ DESTINATION include/${PROJECT_NAME})
install(TARGETS perception_common_core EXPORT ${PROJECT_NAME}Targets
  ARCHIVE DESTINATION lib
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION bin)
ament_export_targets(${PROJECT_NAME}Targets HAS_LIBRARY_TARGET)
ament_export_dependencies(Eigen3 Qhull OpenCV)

# The same core for the launch files, the Python tests and the parity adapters.
lhr_add_binding(lhr_perception_common_core
  CORE perception_common_core SOURCES src/binding.cpp)

if(BUILD_TESTING)
  lhr_add_lint_tests()
  lhr_add_gtest(test_perception SOURCES test/test_perception.cpp LINK perception_common_core)
  lhr_add_gtest(test_cone_color SOURCES test/test_cone_color.cpp LINK perception_common_core)
  find_package(ament_cmake_pytest REQUIRED)
  # The whole folder, so a new test file runs without a CMake change.
  ament_add_pytest_test(pytest test
    WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} TIMEOUT 300)
endif()

ament_package()
