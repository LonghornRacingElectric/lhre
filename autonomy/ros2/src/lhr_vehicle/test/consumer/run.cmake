# cmake -DSOURCE=<test/consumer> -DBINARY=<dir> -P run.cmake
# Configures, builds and runs the consumer against the install colcon test
# puts on AMENT_PREFIX_PATH.
string(REPLACE ":" ";" prefix "$ENV{AMENT_PREFIX_PATH}")
file(REMOVE_RECURSE "${BINARY}")
foreach(step configure build run)
  if(step STREQUAL "configure")
    set(command ${CMAKE_COMMAND} -S ${SOURCE} -B ${BINARY} "-DCMAKE_PREFIX_PATH=${prefix}")
  elseif(step STREQUAL "build")
    set(command ${CMAKE_COMMAND} --build ${BINARY})
  else()
    set(command ${BINARY}/consumer)
  endif()
  execute_process(COMMAND ${command} RESULT_VARIABLE result)
  if(NOT result EQUAL 0)
    message(FATAL_ERROR "consumer: ${step} failed (${result})")
  endif()
endforeach()
