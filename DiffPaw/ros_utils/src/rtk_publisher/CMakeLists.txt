cmake_minimum_required(VERSION 3.0.2)
project(rtk_publisher)

find_package(catkin REQUIRED COMPONENTS
  rospy
  std_msgs
  geometry_msgs
  quadrotor_msgs
)

catkin_package(
  CATKIN_DEPENDS rospy std_msgs geometry_msgs quadrotor_msgs
)

include_directories(
  ${catkin_INCLUDE_DIRS}
)

## Mark executable scripts (Python etc.) for installation
catkin_install_python(PROGRAMS
  scripts/rtk_publisher_node.py
  scripts/rtk_test_subscriber.py
  DESTINATION ${CATKIN_PACKAGE_BIN_DESTINATION}
)
