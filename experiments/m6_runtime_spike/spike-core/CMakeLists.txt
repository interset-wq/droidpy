cmake_minimum_required(VERSION 3.22)
project(pymobile_bridge C)

if(NOT PYTHON_PREFIX_DIR)
    message(FATAL_ERROR "PYTHON_PREFIX_DIR is required")
endif()

add_library(pymobile_bridge SHARED src/main/c/pymobile_bridge.c src/main/c/pymobile_platform.c)
target_include_directories(pymobile_bridge PRIVATE "${PYTHON_PREFIX_DIR}/include/python3.14")
target_link_libraries(pymobile_bridge PRIVATE "${PYTHON_PREFIX_DIR}/lib/libpython3.14.so" log)
target_link_options(pymobile_bridge PRIVATE "-Wl,-z,max-page-size=16384")
