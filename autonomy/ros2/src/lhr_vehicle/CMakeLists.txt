cmake_minimum_required(VERSION 3.22)
project(lhr_vehicle)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
# Before any target: it turns on compile_commands.json, which clang-tidy
# reads, and builds optimized unless told otherwise (lhr_cpp README).
find_package(lhr_cpp REQUIRED)
find_package(ament_index_cpp REQUIRED)
# The yaml-cpp rosdep key (Ubuntu 24.04's libyaml-cpp-dev 0.8), not
# yaml_cpp_vendor: on Jazzy the vendor package only depends on that same key
# and builds its own copy where a platform lacks one, which Ubuntu doesn't.
# CI's rosdep install and jet-sone both get the system library either way.
find_package(yaml-cpp REQUIRED)

# The repo's vehicle/ folder: the car files and the shared loaders in
# vehicle/loader, which know nothing of ROS (vehicle/loader/README.md). The
# dev container mounts the repo at /opt/lhr.
set(LHR_VEHICLE_DIR "" CACHE PATH "The repo's vehicle/ folder")
if(NOT LHR_VEHICLE_DIR)
  foreach(candidate "${CMAKE_CURRENT_SOURCE_DIR}/../../../../vehicle" "/opt/lhr/vehicle")
    if(EXISTS "${candidate}/vehicle.yml" AND EXISTS "${candidate}/autonomy.yml")
      get_filename_component(LHR_VEHICLE_DIR "${candidate}" REALPATH)
      break()
    endif()
  endforeach()
endif()
if(NOT EXISTS "${LHR_VEHICLE_DIR}/vehicle.yml" OR NOT EXISTS "${LHR_VEHICLE_DIR}/autonomy.yml"
   OR NOT EXISTS "${LHR_VEHICLE_DIR}/loader/cpp/src/vehicle.cpp")
  message(FATAL_ERROR
    "lhr_vehicle: cannot find vehicle.yml, autonomy.yml and loader/ in the "
    "repo's vehicle/ folder. Build from a full lhre checkout, or set LHR_VEHICLE_DIR.")
endif()
set(LHR_VEHICLE_LOADER "${LHR_VEHICLE_DIR}/loader")

# The C++ loader, so C++ node shells read vehicle numbers from the same file
# as the Python tools: the shared vehicle_loader source plus this package's
# ament lookup. Consumers write find_package(lhr_vehicle) and link
# lhr_vehicle::vehicle; yaml-cpp and the ament index stay private.
add_library(vehicle SHARED "${LHR_VEHICLE_LOADER}/cpp/src/vehicle.cpp" src/vehicle.cpp)
set_target_properties(vehicle PROPERTIES OUTPUT_NAME lhr_vehicle)
target_include_directories(vehicle PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
  $<BUILD_INTERFACE:${LHR_VEHICLE_LOADER}/cpp/include>
  $<INSTALL_INTERFACE:include/${PROJECT_NAME}>)
target_link_libraries(vehicle PRIVATE yaml-cpp::yaml-cpp ament_index_cpp::ament_index_cpp)

# lhr_cpp's flags (its README): its helpers make node cores, shells and
# bindings, not an installed library, so they're spelled out here.
function(lhr_vehicle_flags target)
  target_compile_features(${target} PUBLIC cxx_std_20)
  set_target_properties(${target} PROPERTIES CXX_EXTENSIONS OFF)
  target_compile_options(${target} PRIVATE
    -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wsign-conversion
    -Wold-style-cast -Wnon-virtual-dtor -Woverloaded-virtual -Wdouble-promotion
    # Python rounds a * b + c twice; GCC on the Orin would fuse it into one
    # rounding and drift from the Python loader in the last bit.
    -ffp-contract=off)
  if(LHR_WERROR AND NOT LHR_SANITIZE)
    target_compile_options(${target} PRIVATE -Werror)
  endif()
  if(LHR_SANITIZE)
    target_compile_options(${target} PRIVATE
      -fsanitize=${LHR_SANITIZE} -fno-sanitize-recover=all -fno-omit-frame-pointer)
    target_link_options(${target} PUBLIC -fsanitize=${LHR_SANITIZE})
  endif()
endfunction()
lhr_vehicle_flags(vehicle)

# LD_PRELOAD gives it to the nodes of a launch (lhr_vehicle/dds.py). It is not part of the
# exported loader, and no sanitizer: it must load into programs that have none.
function(lhr_add_preload_library target source)
  add_library(${target} SHARED ${source})
  target_compile_features(${target} PRIVATE cxx_std_20)
  target_compile_options(${target} PRIVATE -Wall -Wextra -Wpedantic -Wshadow -Wconversion)
  if(LHR_WERROR)
    target_compile_options(${target} PRIVATE -Werror)
  endif()
  target_link_libraries(${target} PRIVATE ${CMAKE_DL_LIBS})
endfunction()
lhr_add_preload_library(lhr_dds_port_lock src/dds_port_lock.cpp)
install(TARGETS lhr_dds_port_lock LIBRARY DESTINATION lib)

install(DIRECTORY include/ "${LHR_VEHICLE_LOADER}/cpp/include/"
  DESTINATION include/${PROJECT_NAME})
install(TARGETS vehicle EXPORT ${PROJECT_NAME}Targets
  ARCHIVE DESTINATION lib
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION bin)
ament_export_targets(${PROJECT_NAME}Targets HAS_LIBRARY_TARGET)

# The shared Python loader, then this package's ament wrapper around it.
ament_python_install_package(vehicle_loader
  PACKAGE_DIR "${LHR_VEHICLE_LOADER}/python/vehicle_loader")
ament_python_install_package(${PROJECT_NAME})
install(DIRECTORY config DESTINATION share/${PROJECT_NAME}
  FILES_MATCHING PATTERN "*.yaml" PATTERN "*.xml")
# install/setup.bash runs this hook, so each program that starts from a shell of this
# workspace gets the DDS profile: the nodes, ros2 bag record and foxglove_bridge. colcon
# reads the description, and a shell that sources only this package runs the .sh file.
set(AMENT_CMAKE_ENVIRONMENT_HOOKS_DESC_fastdds_profile
  "set-if-unset;FASTRTPS_DEFAULT_PROFILES_FILE;share/${PROJECT_NAME}/config/fastdds_profile.xml")
ament_environment_hooks(env-hooks/fastdds_profile.sh)
# The car's numbers live once, in the repo's vehicle/ folder (vehicle/README.md):
# vehicle.yml, which BobSim and the FMU also read, and autonomy.yml beside it.
# Both files go next to record_qos.yaml, since the loaders read vehicle.yml
# from autonomy.yml's folder.
install(FILES "${LHR_VEHICLE_DIR}/vehicle.yml" "${LHR_VEHICLE_DIR}/autonomy.yml"
  DESTINATION share/${PROJECT_NAME}/config)
# In share/ because that is where a package:// URI resolves, which is how
# the viewer fetches orion.stl. lhr_vehicle_viz's vehicle_scene reads the
# parts from here and sends them inside its message instead.
install(DIRECTORY meshes DESTINATION share/${PROJECT_NAME}
  FILES_MATCHING PATTERN "*.stl" PATTERN "*.glb" PATTERN "parts.json")

if(BUILD_TESTING)
  lhr_add_lint_tests()
  lhr_add_gtest(test_vehicle
    SOURCES test/test_vehicle.cpp
    LINK vehicle)
  target_compile_definitions(test_vehicle PRIVATE
    LHR_VEHICLE_YAML="${LHR_VEHICLE_DIR}/autonomy.yml")
  # Prints what the C++ loader reads, for test_cross_language.py to compare
  # with the Python loader. Not installed.
  add_executable(vehicle_dump test/vehicle_dump.cpp)
  target_link_libraries(vehicle_dump PRIVATE vehicle)
  lhr_vehicle_flags(vehicle_dump)
  # test_dds_port_lock.py gives it to the processes that it starts. Not installed.
  lhr_add_preload_library(lock_hook test/lock_hook.cpp)
  # A package linking lhr_vehicle::vehicle, built and run against this
  # install, so a broken export fails here rather than in the first port.
  add_test(NAME consumer
    COMMAND ${CMAKE_COMMAND}
      -DSOURCE=${CMAKE_CURRENT_SOURCE_DIR}/test/consumer
      -DBINARY=${CMAKE_CURRENT_BINARY_DIR}/consumer
      -P ${CMAKE_CURRENT_SOURCE_DIR}/test/consumer/run.cmake)
  find_package(ament_cmake_pytest REQUIRED)
  # The whole folder, so a new test file runs without a CMake change, and
  # from the package source: the flake8 and pep257 tests lint their working
  # directory, which otherwise is the build folder.
  ament_add_pytest_test(pytest test
    WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} TIMEOUT 900
    ENV LHR_VEHICLE_DUMP=$<TARGET_FILE:vehicle_dump>
        LHR_LOCK_HOOK=$<TARGET_FILE:lock_hook>)
endif()

ament_package()
