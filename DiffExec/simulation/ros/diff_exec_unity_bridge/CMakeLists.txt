cmake_minimum_required(VERSION 3.0.2)
project(diff_exec_unity_bridge)
find_package(catkin REQUIRED)
catkin_package()
catkin_install_python(PROGRAMS scripts/so3_flight_state.py scripts/sensor_health.py scripts/monotonic_clock.py
  DESTINATION ${CATKIN_PACKAGE_BIN_DESTINATION})
install(DIRECTORY launch DESTINATION ${CATKIN_PACKAGE_SHARE_DESTINATION})
