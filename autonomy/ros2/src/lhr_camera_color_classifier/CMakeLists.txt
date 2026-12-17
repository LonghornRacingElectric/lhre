cmake_minimum_required(VERSION 3.22)
project(lhr_camera_color_classifier CXX)
find_package(ament_cmake REQUIRED)
find_package(lhr_cpp REQUIRED)
find_package(lhr_perception_common REQUIRED)
find_package(OpenCV REQUIRED COMPONENTS core imgproc)
find_package(sensor_msgs REQUIRED)
lhr_add_core(classifier_core SOURCES src/classifier.cpp
  LINK lhr_perception_common::perception_common_core opencv_core opencv_imgproc)
lhr_add_shell(classifier_shell PLUGIN lhr_camera_color_classifier::ClassifierShell
  EXECUTABLE camera_color_classifier_cpp CORE classifier_core SOURCES src/classifier_shell.cpp
  LINK ${sensor_msgs_TARGETS})
if(BUILD_TESTING)
  lhr_add_lint_tests()
  lhr_add_gtest(test_classifier_core SOURCES test/test_classifier_core.cpp LINK classifier_core)
  lhr_add_gtest(test_classifier_shell SOURCES test/test_classifier_shell.cpp
    LINK classifier_shell)
endif()
ament_package()
