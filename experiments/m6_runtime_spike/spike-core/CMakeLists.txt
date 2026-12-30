cmake_minimum_required(VERSION 3.22)
project(droidpy_bridge C)

if(NOT PYTHON_PREFIX_DIR)
    message(FATAL_ERROR "PYTHON_PREFIX_DIR is required")
endif()

add_library(droidpy_bridge SHARED src/main/c/droidpy_bridge.c src/main/c/droidpy_platform.c)
target_include_directories(droidpy_bridge PRIVATE "${PYTHON_PREFIX_DIR}/include/python3.14")
target_link_libraries(droidpy_bridge PRIVATE "${PYTHON_PREFIX_DIR}/lib/libpython3.14.so" log)
target_link_options(droidpy_bridge PRIVATE "-Wl,-z,max-page-size=16384")
