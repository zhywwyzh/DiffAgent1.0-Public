#include "diff_exec/exec_fsm/state_machine.hpp"

#include <clocale>
#include <cstdio>
#include <exception>

using diff_exec::ros1::DiffExecFsm;

int main(int argc, char** argv) {
  // A C/C++ process starts in the "C" locale even when its environment is
  // UTF-8.  Import LC_CTYPE before rosconsole/log4cxx is initialized so
  // operator-entered Chinese remains UTF-8 in stdout and /rosout.
  if (std::setlocale(LC_CTYPE, "") == nullptr) {
    std::setlocale(LC_CTYPE, "C.UTF-8");
  }
  // Keep readiness messages visible when stdout is redirected.
  std::setvbuf(stdout, nullptr, _IONBF, 0);
  ros::init(argc, argv, "uav_policy_node", ros::init_options::AnonymousName);
  // Keep rosconsole alive for ROS_FATAL if configuration rejects the mode.
  ros::NodeHandle node;
  try {
    DiffExecFsm fsm(node, ros::NodeHandle{"~"});
    ros::AsyncSpinner spinner(4);
    spinner.start();
    ros::waitForShutdown();
  } catch (const std::exception& error) {
    ROS_FATAL("[diff-exec-fsm] startup failed: %s", error.what());
    return 2;
  }
  return 0;
}
