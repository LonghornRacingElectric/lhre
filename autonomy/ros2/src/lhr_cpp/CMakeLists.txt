cmake_minimum_required(VERSION 3.22)
project(lhr_cpp CXX)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
find_package(class_loader REQUIRED)
find_package(Python3 REQUIRED COMPONENTS Interpreter Development)
find_package(pybind11 REQUIRED)
# The flags that every node package gets, from this package's own helpers.
include(${CMAKE_CURRENT_SOURCE_DIR}/cmake/lhr_cpp-extras.cmake)

# The harnesses and the component starter (lhr_cpp.parity, lhr_cpp.timing,
# lhr_cpp.component) and the topic test for Python nodes (lhr_cpp.topic_test).
ament_python_install_package(${PROJECT_NAME})
# Not lhr_add_binding: that one is for a core, and this module loads shells.
pybind11_add_module(lhr_cpp_component MODULE NO_EXTRAS src/component.cpp)
target_link_libraries(lhr_cpp_component PRIVATE
  class_loader::class_loader rclcpp::rclcpp rclcpp_components::component)
_lhr_apply_flags(lhr_cpp_component)
ament_get_python_install_dir(_python_dir)
install(TARGETS lhr_cpp_component LIBRARY DESTINATION ${_python_dir})
install(PROGRAMS scripts/parity.py DESTINATION lib/${PROJECT_NAME} RENAME parity)
install(PROGRAMS scripts/timing.py DESTINATION lib/${PROJECT_NAME} RENAME timing)

# The clock of every shell's timers and ages. lhr_add_shell links it.
add_library(node_clock STATIC src/node_clock.cpp)
# The refusal of a parameter change that has no effect. lhr_add_shell links it.
add_library(fixed_parameters STATIC src/fixed_parameters.cpp)
# The warning about a second publisher, for the shells that read a command topic.
add_library(publisher_watch STATIC src/publisher_watch.cpp)
foreach(_library node_clock fixed_parameters publisher_watch)
  target_include_directories(${_library} PUBLIC
    $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
    $<INSTALL_INTERFACE:include/${PROJECT_NAME}>)
  target_link_libraries(${_library} PUBLIC rclcpp::rclcpp)
  _lhr_apply_flags(${_library})
endforeach()
install(DIRECTORY include/ DESTINATION include/${PROJECT_NAME})
install(TARGETS node_clock fixed_parameters publisher_watch EXPORT ${PROJECT_NAME}Targets
  ARCHIVE DESTINATION lib
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION bin)
ament_export_targets(${PROJECT_NAME}Targets HAS_LIBRARY_TARGET)

# One copy of the style and analysis configs, in autonomy/ros2/ where editors
# and clang-format find them; installed so lhr_add_lint_tests() can name them.
install(FILES
  ${CMAKE_CURRENT_SOURCE_DIR}/../../.clang-format
  ${CMAKE_CURRENT_SOURCE_DIR}/../../.clang-tidy
  DESTINATION share/${PROJECT_NAME}/config)
# The script of the <shell>_threads test lhr_add_shell registers, installed
# next to the extras that name it.
install(FILES cmake/lhr_shell_threads.cmake DESTINATION share/${PROJECT_NAME}/cmake)

if(BUILD_TESTING)
  find_package(ament_cmake_clang_format REQUIRED)
  find_package(ament_cmake_clang_tidy REQUIRED)
  ament_clang_format(CONFIG_FILE ${CMAKE_CURRENT_SOURCE_DIR}/../../.clang-format)
  # The file, not the folder: the cases below build projects with planted bugs
  # in the build folder, and a search of the folder finds them.
  ament_clang_tidy("${CMAKE_BINARY_DIR}/compile_commands.json"
    CONFIG_FILE ${CMAKE_CURRENT_SOURCE_DIR}/../../.clang-tidy TIMEOUT 900)
  find_package(std_msgs REQUIRED)
  add_library(component_fixture SHARED test/component/fixture.cpp)
  target_link_libraries(component_fixture
    rclcpp::rclcpp rclcpp_components::component ${std_msgs_TARGETS})
  _lhr_apply_flags(component_fixture)
  find_package(ament_cmake_pytest REQUIRED)
  # From the package source: the flake8 and pep257 tests lint their working
  # directory, which otherwise is the build folder.
  ament_add_pytest_test(pytest test
    WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} TIMEOUT 300
    ENV LHR_CPP_COMPONENT_FIXTURE=$<TARGET_FILE:component_fixture>)

  lhr_add_gtest(test_node_clock SOURCES test/test_node_clock.cpp LINK node_clock)
  lhr_add_gtest(test_fixed_parameters SOURCES test/test_fixed_parameters.cpp
    LINK fixed_parameters)
  lhr_add_gtest(test_publisher_watch SOURCES test/test_publisher_watch.cpp
    LINK publisher_watch ${std_msgs_TARGETS})
  find_package(visualization_msgs REQUIRED)
  lhr_add_gtest(test_cone_map_stamp SOURCES test/test_cone_map_stamp.cpp
    LINK node_clock ${std_msgs_TARGETS} ${visualization_msgs_TARGETS})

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
  add_test(NAME cmake_core_without_lint
    COMMAND ${CMAKE_COMMAND}
      -C ${_cases}/prefix.cmake
      -DLHR_CPP_EXTRAS=${CMAKE_CURRENT_SOURCE_DIR}/cmake/lhr_cpp-extras.cmake
      -S ${CMAKE_CURRENT_SOURCE_DIR}/test/cmake/core_without_lint
      -B ${_cases}/core_without_lint)
  set_tests_properties(cmake_core_without_lint PROPERTIES
    PASS_REGULAR_EXPRESSION "never calls lhr_add_lint_tests")
  # Optimized unless told otherwise, and told otherwise is obeyed.
  foreach(spec "default||RelWithDebInfo" "debug|-DCMAKE_BUILD_TYPE=Debug|Debug")
    string(REPLACE "|" ";" spec "${spec}")
    list(GET spec 0 name)
    list(GET spec 1 arg)
    list(GET spec 2 expect)
    add_test(NAME cmake_build_type_${name}
      COMMAND ${CMAKE_COMMAND}
        -C ${_cases}/prefix.cmake ${arg}
        -DLHR_CPP_EXTRAS=${CMAKE_CURRENT_SOURCE_DIR}/cmake/lhr_cpp-extras.cmake
        -S ${CMAKE_CURRENT_SOURCE_DIR}/test/cmake/build_type
        -B ${_cases}/build_type_${name})
    set_tests_properties(cmake_build_type_${name} PROPERTIES
      PASS_REGULAR_EXPRESSION "build type after lhr_cpp: ${expect}\n")
  endforeach()
  # The "core" label decides what runs under TSan, so a gtest that links ROS,
  # directly through an imported target or through a library, must not get it.
  add_test(NAME cmake_gtest_labels
    COMMAND ${CMAKE_COMMAND}
      -C ${_cases}/prefix.cmake
      -DLHR_CPP_EXTRAS=${CMAKE_CURRENT_SOURCE_DIR}/cmake/lhr_cpp-extras.cmake
      -S ${CMAKE_CURRENT_SOURCE_DIR}/test/cmake/gtest_labels
      -B ${_cases}/gtest_labels)
  set(_off "ROS_AUTOMATIC_DISCOVERY_RANGE=OFF")
  set_tests_properties(cmake_gtest_labels PROPERTIES PASS_REGULAR_EXPRESSION
    "gtest plain: core, ${_off}\n-- gtest direct_ros: not core, ${_off}\n-- gtest indirect_ros: not core, ${_off}\n-- gtest named_ros: not core, ${_off}\n")

  # CI runs clang-tidy in its own job, by the label ament_clang_tidy gives its
  # test, and leaves that label out of the autonomy job (tools/ci/README.md).
  # So the label must select the clang-tidy test of lhr_add_lint_tests() and
  # nothing else, and a finding must fail that test. The case loads the
  # installed extras, which find the installed configs.
  add_test(NAME lint_labels
    COMMAND ${CMAKE_COMMAND}
      -DPREFIX_FILE=${_cases}/prefix.cmake
      -DEXTRAS=${CMAKE_INSTALL_PREFIX}/share/${PROJECT_NAME}/cmake/lhr_cpp-extras.cmake
      -DSOURCE=${CMAKE_CURRENT_SOURCE_DIR}/test/cmake/lint_labels
      -DBINARY=${_cases}/lint_labels
      -DCTEST=${CMAKE_CTEST_COMMAND}
      -P ${CMAKE_CURRENT_SOURCE_DIR}/test/cmake/run_lint_labels_case.cmake)

  # TSan skips shells because their code runs on one thread, so the check
  # behind that has to fail a shell that starts a thread, makes a callback
  # group (here two headers down) or picks a multi-threaded executor, even
  # after a "/*" in a string, and pass one that only includes a core that
  # starts threads and only names them in a string.
  set(_shell_cases
    "clean|TRUE|executor in clean_shell.cpp, clean_shell.hpp[.]"
    "thread|FALSE|thread_shell.cpp:9: std::thread"
    "string|FALSE|string_shell.cpp:12: std::thread"
    "group|FALSE|include/fixture/group_helper.hpp:11: create_callback_group"
    "executor|FALSE|executor_shell.cpp:9: MultiThreadedExecutor")
  foreach(spec IN LISTS _shell_cases)
    string(REPLACE "|" ";" spec "${spec}")
    list(GET spec 0 case)
    list(GET spec 1 pass)
    list(GET spec 2 expect)
    add_test(NAME shell_threads_${case}
      COMMAND ${CMAKE_COMMAND}
        -DCASE=${case} -DPASS=${pass} "-DEXPECT=${expect}"
        -DPREFIX_FILE=${_cases}/prefix.cmake
        -DEXTRAS=${CMAKE_CURRENT_SOURCE_DIR}/cmake/lhr_cpp-extras.cmake
        -DSOURCE=${CMAKE_CURRENT_SOURCE_DIR}/test/cmake/shell_threads
        -DBINARY=${_cases}/shell_threads_${case}
        -DCTEST=${CMAKE_CTEST_COMMAND}
        -P ${CMAKE_CURRENT_SOURCE_DIR}/test/cmake/run_shell_threads_case.cmake)
  endforeach()

  # The sanitizer builds are only worth running if they catch bugs, so each
  # case builds a small core under LHR_SANITIZE, runs one planted bug and
  # expects the sanitizer's report, then expects a clean run without it.
  set(_sanitize_cases
    "heap_overflow|address,undefined|AddressSanitizer: heap-buffer-overflow"
    "signed_overflow|address,undefined|runtime error: signed integer overflow"
    "data_race|thread|ThreadSanitizer: data race")
  foreach(spec IN LISTS _sanitize_cases)
    string(REPLACE "|" ";" spec "${spec}")
    list(GET spec 0 bug)
    list(GET spec 1 mode)
    list(GET spec 2 expect)
    add_test(NAME sanitize_${bug}
      COMMAND ${CMAKE_COMMAND}
        -DCASE=${bug} -DMODE=${mode} "-DEXPECT=${expect}"
        -DPREFIX_FILE=${_cases}/prefix.cmake
        -DEXTRAS=${CMAKE_CURRENT_SOURCE_DIR}/cmake/lhr_cpp-extras.cmake
        -DSOURCE=${CMAKE_CURRENT_SOURCE_DIR}/test/cmake/sanitize
        -DBINARY=${_cases}/sanitize_${bug}
        -P ${CMAKE_CURRENT_SOURCE_DIR}/test/cmake/run_sanitizer_case.cmake)
    # Skipped, never passed, on a host whose kernel stops the sanitizer
    # runtime from starting; CI sets LHR_REQUIRE_SANITIZERS so it fails there
    # instead (run_sanitizer_case.cmake).
    set_tests_properties(sanitize_${bug} PROPERTIES
      SKIP_REGULAR_EXPRESSION "sanitizer runtime can't start on this host")
  endforeach()
  # How those cases tell a run that started from one the runtime never got
  # going, on canned results, since a healthy host shows only the first kind.
  add_test(NAME sanitizer_started
    COMMAND ${CMAKE_COMMAND}
      -P ${CMAKE_CURRENT_SOURCE_DIR}/test/cmake/test_sanitizer_started.cmake)
endif()

ament_package(CONFIG_EXTRAS cmake/lhr_cpp-extras.cmake)
