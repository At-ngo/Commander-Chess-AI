cmake_minimum_required(VERSION 3.24)
project(commander_engine VERSION 0.1.0 LANGUAGES CXX)

option(COMMANDER_CHESS_BUILD_PYTHON "Build the Pybind11 extension" OFF)

add_library(commander_engine STATIC
    src/geometry.cpp src/engine.cpp src/initial.cpp src/search.cpp src/search_profiled.cpp
    src/cchef_context.cpp src/cchef_position.cpp src/cchef_mobility.cpp
    src/cchef_tactical.cpp src/cchef_checks.cpp
    src/fast_engine.cpp src/fast_cchef.cpp)
target_include_directories(commander_engine PUBLIC include)
target_compile_features(commander_engine PUBLIC cxx_std_17)
if(MSVC)
    target_compile_options(commander_engine PRIVATE /utf-8 /fp:precise)
elseif(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(commander_engine PRIVATE -ffp-contract=off)
endif()
set_target_properties(commander_engine PROPERTIES POSITION_INDEPENDENT_CODE ON)
if(MINGW)
    target_link_options(commander_engine INTERFACE -static)
endif()

add_executable(commander-engine src/main.cpp)
target_link_libraries(commander-engine PRIVATE commander_engine)

include(CTest)
if(BUILD_TESTING)
    add_executable(commander_geometry_test tests/geometry.cpp)
    target_link_libraries(commander_geometry_test PRIVATE commander_engine)
    add_test(NAME commander_geometry COMMAND commander_geometry_test)
    add_executable(commander_engine_test tests/engine.cpp)
    target_link_libraries(commander_engine_test PRIVATE commander_engine)
    add_test(NAME commander_engine_rules COMMAND commander_engine_test)
    add_test(NAME commander_initial_perft COMMAND commander-engine perft --initial --depth 2)
    set_tests_properties(commander_initial_perft PROPERTIES PASS_REGULAR_EXPRESSION "^13000")
endif()

if(COMMANDER_CHESS_BUILD_PYTHON)
    set(PYBIND11_FINDPYTHON ON)
    find_package(Python REQUIRED COMPONENTS Interpreter Development.Module)
    find_package(pybind11 CONFIG REQUIRED)
    pybind11_add_module(commander_game_engine_native src/bindings.cpp)
    target_link_libraries(commander_game_engine_native PRIVATE commander_engine)
    install(TARGETS commander_game_engine_native LIBRARY DESTINATION . RUNTIME DESTINATION .)
endif()
