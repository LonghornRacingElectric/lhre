# A package using lhr_vehicle the way a node shell does. The consumer test
# configures, builds and runs it against the installed lhr_vehicle.
cmake_minimum_required(VERSION 3.22)
project(lhr_vehicle_consumer CXX)

find_package(lhr_vehicle REQUIRED)

add_executable(consumer main.cpp)
target_link_libraries(consumer lhr_vehicle::vehicle)
target_compile_options(consumer PRIVATE -Wall -Wextra -Wpedantic -Werror)
