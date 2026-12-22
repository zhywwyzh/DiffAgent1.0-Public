cmake_minimum_required(VERSION 3.0.2)
project(diff_exec)

find_package(OpenCV REQUIRED)
find_package(CURL REQUIRED)
find_package(PkgConfig REQUIRED)
find_package(yaml-cpp REQUIRED)
pkg_check_modules(JSONCPP REQUIRED jsoncpp)

find_package(catkin REQUIRED COMPONENTS
  cv_bridge
  geometry_msgs
  mavros_msgs
  message_generation
  traj_utils
  nav_msgs
  quadrotor_msgs
  roscpp
  rospy
  sensor_msgs
  std_msgs
)

add_message_files(FILES MotionCommand.msg MotionStatus.msg PlannerExecution.msg)
generate_messages(DEPENDENCIES std_msgs geometry_msgs traj_utils)

catkin_package(
  CATKIN_DEPENDS message_runtime traj_utils cv_bridge geometry_msgs mavros_msgs nav_msgs quadrotor_msgs roscpp rospy sensor_msgs std_msgs
)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

set(alpha_compile_options
  -O3
  -DNDEBUG
  -D_FORTIFY_SOURCE=2
  -fstack-protector-strong
  -fvisibility=hidden
)
set(alpha_warnings -Wall -Wextra -Wpedantic)

add_library(exec_alpha_operator_commands STATIC src/inference/operator_commands.cpp)
target_include_directories(exec_alpha_operator_commands PUBLIC include)
target_compile_options(exec_alpha_operator_commands PRIVATE ${alpha_compile_options} ${alpha_warnings})

add_library(exec_alpha_core STATIC
  src/algorithms/geometry.cpp
  src/algorithms/motion_waypoints.cpp
  src/algorithms/camera_geometry.cpp
  src/algorithms/indexed_waypoint.cpp
  src/algorithms/pixel_to_world.cpp
  src/algorithms/search_policy.cpp
  src/inference/text_command_planner.cpp
  src/algorithms/object_top_estimation.cpp
  src/inference/vlm_client.cpp
)
target_include_directories(exec_alpha_core
  PUBLIC include ${OpenCV_INCLUDE_DIRS}
  PRIVATE ${CURL_INCLUDE_DIRS} ${JSONCPP_INCLUDE_DIRS}
)
target_compile_options(exec_alpha_core PRIVATE ${alpha_compile_options} ${alpha_warnings})
target_link_libraries(exec_alpha_core
  PUBLIC exec_alpha_operator_commands ${OpenCV_LIBRARIES}
  PRIVATE ${CURL_LIBRARIES} ${JSONCPP_LIBRARIES}
)

add_executable(diff_exec_planner_adapter src/nodes/planner_adapter_node.cpp)
add_executable(diff_exec_terminal src/nodes/operator_terminal_node.cpp)
target_compile_options(diff_exec_terminal PRIVATE ${alpha_warnings})
target_include_directories(diff_exec_terminal PRIVATE ${JSONCPP_INCLUDE_DIRS})
target_link_libraries(diff_exec_terminal PRIVATE exec_alpha_operator_commands ${JSONCPP_LIBRARIES})

add_executable(diff_exec_fsm
  src/nodes/exec_fsm_node.cpp
  src/exec_fsm/lifecycle.cpp
  src/exec_fsm/setup.cpp
  src/exec_fsm/requests.cpp
  src/exec_fsm/command_planning.cpp
  src/exec_fsm/target_search.cpp
  src/exec_fsm/flight_operations.cpp
  src/exec_fsm/motion_execution.cpp
  src/exec_fsm/monitor.cpp
  src/sensors/sensor_fusion.cpp
)
target_compile_options(diff_exec_fsm PRIVATE ${alpha_warnings})
target_link_libraries(diff_exec_fsm PRIVATE exec_alpha_core yaml-cpp)

set(alpha_ros_targets
  diff_exec_planner_adapter
  diff_exec_terminal
  diff_exec_fsm
)
foreach(target IN LISTS alpha_ros_targets)
  target_include_directories(${target} PRIVATE include)
  target_include_directories(${target} PRIVATE ${catkin_INCLUDE_DIRS})
  target_compile_options(${target} PRIVATE ${alpha_compile_options})
  set_target_properties(${target} PROPERTIES LINK_FLAGS "-Wl,-s,-z,relro,-z,now")
  target_link_libraries(${target} PRIVATE ${catkin_LIBRARIES})
  add_dependencies(${target} ${catkin_EXPORTED_TARGETS} ${${PROJECT_NAME}_EXPORTED_TARGETS})
endforeach()

if(CATKIN_ENABLE_TESTING)
  get_filename_component(DIFF_EXEC_PACKAGE_SOURCE "${CMAKE_CURRENT_SOURCE_DIR}" REALPATH)
  set(alpha_tests_dir "${DIFF_EXEC_PACKAGE_SOURCE}/../../../../tests")

  add_executable(test_alpha_native_commands "${alpha_tests_dir}/test_alpha_native_commands.cpp")
  target_compile_options(test_alpha_native_commands PRIVATE -UNDEBUG)
  target_link_libraries(test_alpha_native_commands PRIVATE exec_alpha_core)
  add_test(NAME test_alpha_native_commands COMMAND test_alpha_native_commands)

  add_executable(test_alpha_indexed_waypoint "${alpha_tests_dir}/test_alpha_indexed_waypoint.cpp")
  target_compile_options(test_alpha_indexed_waypoint PRIVATE -UNDEBUG)
  target_link_libraries(test_alpha_indexed_waypoint PRIVATE exec_alpha_core)
  add_test(NAME test_alpha_indexed_waypoint COMMAND test_alpha_indexed_waypoint)

  add_executable(test_alpha_vlm_grounding "${alpha_tests_dir}/test_alpha_vlm_grounding.cpp")
  target_include_directories(test_alpha_vlm_grounding PRIVATE ${JSONCPP_INCLUDE_DIRS})
  target_link_libraries(test_alpha_vlm_grounding PRIVATE exec_alpha_core ${JSONCPP_LIBRARIES})
  add_test(NAME test_alpha_vlm_grounding COMMAND ${CMAKE_COMMAND} -E env
    "VLN_ALPHA_TEST_BIN_DIR=$<TARGET_FILE_DIR:test_alpha_vlm_grounding>"
    "${PYTHON_EXECUTABLE}" "${alpha_tests_dir}/test_alpha_vlm_grounding.py" -v)

  add_executable(test_alpha_cloud_input "${alpha_tests_dir}/test_alpha_cloud_input.cpp" src/sensors/sensor_fusion.cpp)
  target_include_directories(test_alpha_cloud_input PRIVATE include ${catkin_INCLUDE_DIRS})
  target_link_libraries(test_alpha_cloud_input PRIVATE exec_alpha_core ${catkin_LIBRARIES})
  add_dependencies(test_alpha_cloud_input ${catkin_EXPORTED_TARGETS})
  add_test(NAME test_alpha_cloud_input COMMAND ${CMAKE_COMMAND} -E env
    "VLN_ALPHA_TEST_BIN_DIR=$<TARGET_FILE_DIR:test_alpha_cloud_input>"
    "${PYTHON_EXECUTABLE}" "${alpha_tests_dir}/test_alpha_release_sources.py"
    AlphaReleaseSourceTests.test_alpha_cloud_input -v)

  add_test(NAME test_alpha_fsm_modes COMMAND ${CMAKE_COMMAND} -E env
    "VLN_ALPHA_TEST_BIN_DIR=$<TARGET_FILE_DIR:diff_exec_fsm>"
    "${PYTHON_EXECUTABLE}" "${alpha_tests_dir}/test_alpha_release_sources.py"
    AlphaReleaseSourceTests.test_fsm_output_mode_controls_unity_depth_subscription
    AlphaReleaseSourceTests.test_indexed_search_uses_common_handover_and_above_clearance -v)
endif()

install(TARGETS ${alpha_ros_targets}
  RUNTIME DESTINATION ${CATKIN_PACKAGE_BIN_DESTINATION}
)
