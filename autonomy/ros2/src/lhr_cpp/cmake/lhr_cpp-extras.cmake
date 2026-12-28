# Helpers for autonomy C++ node packages (ADR-020). find_package(lhr_cpp)
# loads them; the package README shows how a node package uses them.

option(LHR_WERROR "Treat compiler warnings as errors in lhr_cpp targets" ON)

# Sanitizers for every lhr_cpp target, "address,undefined" or "thread";
# scripts/sanitize.sh builds and tests with each. ASan and TSan can't share a
# build.
set(LHR_SANITIZE "" CACHE STRING
  "Sanitizers for lhr_cpp targets, such as address,undefined or thread")
if(LHR_SANITIZE MATCHES "address" AND LHR_SANITIZE MATCHES "thread")
  message(FATAL_ERROR
    "LHR_SANITIZE=${LHR_SANITIZE}: ASan and TSan can't share a build")
endif()

# colcon, scripts/build.sh and CI pass no build type, and CMake then compiles
# without optimization: the example's C++ core ran 190x slower than its NumPy
# version that way (lhr_cpp.timing). A port exists to be faster, so without a
# build type a package using these helpers builds RelWithDebInfo: -O2, debug
# info, asserts off. A build type given on the command line wins.
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE RelWithDebInfo CACHE STRING
    "Build type; lhr_cpp defaults it to RelWithDebInfo" FORCE)
  message(STATUS "lhr_cpp: no CMAKE_BUILD_TYPE given, building RelWithDebInfo")
endif()

# One warning set for every node package, so no port quietly relaxes it.
set(_LHR_WARNINGS
  -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wsign-conversion
  -Wold-style-cast -Wnon-virtual-dtor -Woverloaded-virtual -Wdouble-promotion)

# Anything a core links or includes, directly or through other targets, that
# matches these brings ROS in. The /opt/ros/ paths catch every installed ROS
# package, including ones whose target names match nothing above them.
set(_LHR_ROS_LINK
  "rclcpp|rcutils|rmw|rosidl|ament_|tf2|_msgs|builtin_interfaces|/opt/ros/")
set(_LHR_ROS_INCLUDE "/opt/ros/|/include/rclcpp")

find_package(rclcpp REQUIRED)
find_package(rclcpp_components REQUIRED)

# clang-tidy reads each file's flags from the build's compile_commands.json.
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
# The style and analysis configs, installed from autonomy/ros2/ by lhr_cpp.
get_filename_component(_LHR_CPP_CONFIG_DIR "${CMAKE_CURRENT_LIST_DIR}/../config" ABSOLUTE)
# The <shell>_threads test's script, next to this file in the source tree and
# once installed.
set(_LHR_SHELL_THREADS "${CMAKE_CURRENT_LIST_DIR}/lhr_shell_threads.cmake")

function(_lhr_apply_flags target)
  target_compile_features(${target} PUBLIC cxx_std_20)
  set_target_properties(${target} PROPERTIES
    CXX_EXTENSIONS OFF
    POSITION_INDEPENDENT_CODE ON)
  target_compile_options(${target} PRIVATE ${_LHR_WARNINGS})
  # Not under sanitizers: GCC's manual warns they cause false warnings (one
  # turned up in pybind11's own headers at -O2), and the normal build already
  # holds every target to -Werror.
  if(LHR_WERROR AND NOT LHR_SANITIZE)
    target_compile_options(${target} PRIVATE -Werror)
  endif()
  if(LHR_SANITIZE)
    # No recovery, so the first report fails the test, and frame pointers so
    # the report's stack is readable.
    target_compile_options(${target} PRIVATE
      -fsanitize=${LHR_SANITIZE} -fno-sanitize-recover=all
      -fno-omit-frame-pointer)
    # PUBLIC, so whatever links a core links the sanitizer runtime too.
    target_link_options(${target} PUBLIC -fsanitize=${LHR_SANITIZE})
  endif()
endfunction()

# Looks for ROS reachable from <start>: its own links and include
# directories, then whatever each linked target exports. On the first hit it
# sets <kind> to "link" or "include", <item> to the target that carries it
# and <what> to the library or directory; otherwise <kind> is empty.
function(_lhr_find_ros start kind item what)
  set(queue ${start})
  set(seen "")
  while(queue)
    list(POP_FRONT queue current)
    if(current IN_LIST seen)
      continue()
    endif()
    list(APPEND seen ${current})
    # A dependency only passes on what it exports.
    if(current STREQUAL start)
      set(link_props LINK_LIBRARIES INTERFACE_LINK_LIBRARIES)
      set(include_props INCLUDE_DIRECTORIES INTERFACE_INCLUDE_DIRECTORIES)
    else()
      set(link_props INTERFACE_LINK_LIBRARIES)
      set(include_props INTERFACE_INCLUDE_DIRECTORIES)
    endif()
    foreach(prop IN LISTS link_props)
      get_target_property(libs ${current} ${prop})
      if(NOT libs)
        continue()
      endif()
      foreach(lib IN LISTS libs)
        # CMake writes a static library's private dependencies this way.
        string(REGEX REPLACE "^\\$<LINK_ONLY:(.*)>$" "\\1" lib "${lib}")
        if(lib MATCHES "${_LHR_ROS_LINK}")
          set(${kind} link PARENT_SCOPE)
          set(${item} ${current} PARENT_SCOPE)
          set(${what} ${lib} PARENT_SCOPE)
          return()
        endif()
        if(TARGET "${lib}")
          list(APPEND queue "${lib}")
        endif()
      endforeach()
    endforeach()
    foreach(prop IN LISTS include_props)
      get_target_property(dirs ${current} ${prop})
      if(NOT dirs)
        continue()
      endif()
      foreach(dir IN LISTS dirs)
        if(dir MATCHES "${_LHR_ROS_INCLUDE}")
          set(${kind} include PARENT_SCOPE)
          set(${item} ${current} PARENT_SCOPE)
          set(${what} ${dir} PARENT_SCOPE)
          return()
        endif()
      endforeach()
    endforeach()
  endwhile()
  set(${kind} "" PARENT_SCOPE)
endfunction()

# Fails the configure step if a core links or includes ROS, directly or
# through any target it links, so a helper library that links rclcpp, or a
# ROS package with an unfamiliar name, can't carry ROS in. Runs when the core
# is declared and again when the directory finishes, which catches a
# target_link_libraries() added after lhr_add_core().
function(_lhr_check_core core)
  _lhr_find_ros(${core} kind item what)
  if(kind)
    message(FATAL_ERROR
      "lhr_add_core(${core}): a core must not ${kind} ROS, but ${item} "
      "${kind}s ${what}. Move ROS code into the shell (ADR-020).")
  endif()
endfunction()

# lhr_add_core(<target> SOURCES <files>... [LINK <targets>...]
#              [INCLUDE_DIR <dir>])
# A static library with the node's logic. Its headers come from INCLUDE_DIR,
# by default the package's include/. LINK is for non-ROS libraries such as
# Eigen3::Eigen.
function(lhr_add_core target)
  cmake_parse_arguments(ARG "" "INCLUDE_DIR" "SOURCES;LINK" ${ARGN})
  if(NOT ARG_SOURCES)
    message(FATAL_ERROR "lhr_add_core(${target}): SOURCES is required")
  endif()
  if(NOT ARG_INCLUDE_DIR)
    set(ARG_INCLUDE_DIR ${CMAKE_CURRENT_SOURCE_DIR}/include)
  endif()
  add_library(${target} STATIC ${ARG_SOURCES})
  target_include_directories(${target} PUBLIC
    $<BUILD_INTERFACE:${ARG_INCLUDE_DIR}>)
  if(ARG_LINK)
    target_link_libraries(${target} PUBLIC ${ARG_LINK})
  endif()
  _lhr_apply_flags(${target})
  _lhr_check_core(${target})
  # A deferred call expands its arguments when it runs, after this function's
  # variables are gone, so bake the target name in now.
  cmake_language(EVAL CODE
    "cmake_language(DEFER CALL _lhr_check_core \"${target}\")")
  get_property(lint_check DIRECTORY PROPERTY _LHR_LINT_CHECK_SCHEDULED)
  if(BUILD_TESTING AND NOT lint_check)
    set_property(DIRECTORY PROPERTY _LHR_LINT_CHECK_SCHEDULED ON)
    cmake_language(DEFER CALL _lhr_require_lint_tests)
  endif()
endfunction()

# A package with a core has to lint it; runs when the directory finishes.
function(_lhr_require_lint_tests)
  get_property(added DIRECTORY PROPERTY _LHR_LINT_TESTS_ADDED)
  if(NOT added)
    message(FATAL_ERROR
      "${PROJECT_NAME} declares a core but never calls lhr_add_lint_tests(). "
      "Every C++ package runs clang-format and clang-tidy in colcon test "
      "(ADR-020).")
  endif()
endfunction()

# lhr_add_lint_tests()
# clang-format and clang-tidy as this package's colcon tests, with the
# configs in autonomy/ros2/. clang-format checks every C++ file in the
# package; clang-tidy checks the sources in compile_commands.json except
# test/, and reports findings in this package's include/ only.
function(lhr_add_lint_tests)
  set_property(DIRECTORY PROPERTY _LHR_LINT_TESTS_ADDED ON)
  if(NOT BUILD_TESTING)
    return()
  endif()
  find_package(ament_cmake_clang_format REQUIRED)
  find_package(ament_cmake_clang_tidy REQUIRED)
  ament_clang_format(CONFIG_FILE "${_LHR_CPP_CONFIG_DIR}/.clang-format")
  # A shell's translation unit pulls in most of rclcpp, so give it time.
  ament_clang_tidy("${CMAKE_BINARY_DIR}"
    CONFIG_FILE "${_LHR_CPP_CONFIG_DIR}/.clang-tidy" JOBS 4 TIMEOUT 900)
endfunction()

# Absolute paths of <target>'s non-generated sources.
function(_lhr_target_sources target out)
  get_target_property(dir ${target} SOURCE_DIR)
  get_target_property(sources ${target} SOURCES)
  set(found "")
  if(sources)
    foreach(source IN LISTS sources)
      if(NOT source MATCHES "^\\$<")
        get_filename_component(source "${source}" ABSOLUTE BASE_DIR "${dir}")
        list(APPEND found "${source}")
      endif()
    endforeach()
  endif()
  set(${out} "${found}" PARENT_SCOPE)
endfunction()

# Writes what the <shell>_threads test reads (lhr_shell_threads.cmake). Runs
# when the directory finishes, so sources added after lhr_add_shell() count.
# A file, because add_test would split the lists.
function(_lhr_write_shell_threads_args shell core args)
  get_target_property(root ${shell} SOURCE_DIR)
  _lhr_target_sources(${shell} sources)
  set(core_sources "")
  set(dirs "${root}/include")
  set(holders ${shell})
  if(TARGET ${core})
    get_target_property(imported ${core} IMPORTED)
    if(NOT imported)
      _lhr_target_sources(${core} core_sources)
    endif()
    list(APPEND holders ${core})
  endif()
  foreach(holder IN LISTS holders)
    foreach(prop INCLUDE_DIRECTORIES INTERFACE_INCLUDE_DIRECTORIES)
      get_target_property(found ${holder} ${prop})
      if(NOT found)
        continue()
      endif()
      foreach(dir IN LISTS found)
        string(REGEX REPLACE "^\\$<BUILD_INTERFACE:(.*)>$" "\\1" dir "${dir}")
        if(NOT dir MATCHES "\\$<")
          list(APPEND dirs "${dir}")
        endif()
      endforeach()
    endforeach()
  endforeach()
  file(WRITE "${args}"
    "set(SHELL [==[${shell}]==])\n"
    "set(ROOT [==[${root}]==])\n"
    "set(SOURCES [==[${sources}]==])\n"
    "set(CORE_SOURCES [==[${core_sources}]==])\n"
    "set(INCLUDE_DIRS [==[${dirs}]==])\n")
endfunction()

# lhr_add_shell(<target> PLUGIN <class> EXECUTABLE <name> CORE <core>
#               SOURCES <files>... [LINK <targets>...])
# The rclcpp component for a core. It is registered with rclcpp_components,
# so launch can load PLUGIN into any container, and EXECUTABLE runs it alone
# on a single-threaded executor. LINK is for message and other ROS targets.
# With BUILD_TESTING it adds the test <target>_threads, which fails if the
# shell's own code starts threads, makes callback groups or picks a
# multi-threaded executor (lhr_shell_threads.cmake says why).
function(lhr_add_shell target)
  cmake_parse_arguments(ARG "" "PLUGIN;EXECUTABLE;CORE" "SOURCES;LINK" ${ARGN})
  foreach(required PLUGIN EXECUTABLE CORE SOURCES)
    if(NOT ARG_${required})
      message(FATAL_ERROR "lhr_add_shell(${target}): ${required} is required")
    endif()
  endforeach()
  add_library(${target} SHARED ${ARG_SOURCES})
  target_link_libraries(${target} PUBLIC
    ${ARG_CORE} rclcpp::rclcpp rclcpp_components::component ${ARG_LINK})
  # The clock of the shell's timers and ages (node_clock.hpp), and the refusal
  # of a parameter change at run time (fixed_parameters.hpp). The tests of
  # these helpers load them without the installed package.
  foreach(library node_clock fixed_parameters)
    if(TARGET lhr_cpp::${library})
      target_link_libraries(${target} PUBLIC lhr_cpp::${library})
    endif()
  endforeach()
  _lhr_apply_flags(${target})
  rclcpp_components_register_node(${target}
    PLUGIN "${ARG_PLUGIN}"
    EXECUTABLE ${ARG_EXECUTABLE})
  install(TARGETS ${target}
    ARCHIVE DESTINATION lib
    LIBRARY DESTINATION lib
    RUNTIME DESTINATION bin)
  if(BUILD_TESTING)
    set(args "${CMAKE_CURRENT_BINARY_DIR}/lhr_shell_threads/${target}.cmake")
    # A deferred call expands its arguments when it runs, so bake them in.
    cmake_language(EVAL CODE
      "cmake_language(DEFER CALL _lhr_write_shell_threads_args \"${target}\" \"${ARG_CORE}\" \"${args}\")")
    add_test(NAME ${target}_threads
      COMMAND ${CMAKE_COMMAND} -DARGS=${args} -P ${_LHR_SHELL_THREADS})
  endif()
endfunction()

function(_lhr_add_binding module)
  cmake_parse_arguments(ARG "" "CORE" "SOURCES" ${ARGN})
  foreach(required CORE SOURCES)
    if(NOT ARG_${required})
      message(FATAL_ERROR "lhr_add_binding(${module}): ${required} is required")
    endif()
  endforeach()
  find_package(Python3 REQUIRED COMPONENTS Interpreter Development)
  find_package(pybind11 REQUIRED)
  # NO_EXTRAS: no link-time optimization or stripping, which only slow the
  # build of a test-and-tools module.
  pybind11_add_module(${module} MODULE NO_EXTRAS ${ARG_SOURCES})
  target_link_libraries(${module} PRIVATE ${ARG_CORE})
  _lhr_apply_flags(${module})
  ament_get_python_install_dir(python_install_dir)
  install(TARGETS ${module} LIBRARY DESTINATION ${python_install_dir})
endfunction()

# lhr_add_binding(<module> CORE <core> SOURCES <files>...)
# A pybind11 module of the core for Python tests and tools, installed on the
# package's Python path. Take arrays as py::buffer, not through pybind11's
# NumPy or Eigen headers: apt's pybind11 crashes on NumPy 2 (ADR-020).
# A macro, not a function: the PYTHONPATH hook has to be registered in the
# package's own scope, where ament_package() reads it. A package that also
# calls ament_python_install_package() registers the same hook only once.
macro(lhr_add_binding module)
  find_package(ament_cmake_python REQUIRED)
  _lhr_add_binding(${module} ${ARGN})
  _ament_cmake_python_register_environment_hook()
endmacro()

# lhr_add_gtest(<name> SOURCES <files>... [LINK <targets>...])
# A gtest under the same flags. Link a core to test it alone, or the shell
# to test its parameters and message handling. A test that reaches no ROS
# through LINK is labeled "core": those run under ThreadSanitizer, which
# can't run the rest because rclcpp and DDS aren't built with it.
# No test finds the nodes of another process: colcon tests packages at the same
# time, and they use the same topic names. Nodes in one process still connect.
function(lhr_add_gtest name)
  cmake_parse_arguments(ARG "" "" "SOURCES;LINK" ${ARGN})
  find_package(ament_cmake_gtest REQUIRED)
  ament_add_gtest(${name} ${ARG_SOURCES})
  if(NOT TARGET ${name})
    return()
  endif()
  target_link_libraries(${name} ${ARG_LINK})
  _lhr_apply_flags(${name})
  set_property(TEST ${name} APPEND PROPERTY
    ENVIRONMENT ROS_AUTOMATIC_DISCOVERY_RANGE=OFF)
  set(reaches_ros FALSE)
  foreach(lib IN LISTS ARG_LINK)
    # The name first: an imported ROS target, such as a workspace message
    # package's typesupport, may export nothing that looks like ROS.
    if(lib MATCHES "${_LHR_ROS_LINK}")
      set(reaches_ros TRUE)
    elseif(TARGET ${lib})
      _lhr_find_ros(${lib} kind item what)
      if(kind)
        set(reaches_ros TRUE)
      endif()
    endif()
  endforeach()
  if(NOT reaches_ros)
    set_property(TEST ${name} APPEND PROPERTY LABELS core)
  endif()
endfunction()
