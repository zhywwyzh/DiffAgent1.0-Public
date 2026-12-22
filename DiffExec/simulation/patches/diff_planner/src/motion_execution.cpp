#include <plan_manage/diff_replan_fsm.h>
#include <plan_manage/curve_brake.h>
#include <diff_exec/MotionCommand.h>

namespace diff_planner {
using Motion = diff_exec::MotionCommand;

void DiffReplanFSM::motionCallback(const diff_exec::PlannerExecutionConstPtr& request) {
  action_ = *request;
  if (action_.motion_kind == Motion::STOP) {
    softStop();
    return;
  }
  if (action_.motion_kind == Motion::ROTATE) {
    action_.final_segment = true;
    execution_pub_.publish(action_);
    return;
  }
  const auto& p = action_.target;
  const Eigen::Vector3d goal(p.x, p.y, p.z);
  if (planner_manager_->grid_map_->getInflateOccupancy(goal) == -1) {
    ROS_WARN("The goal is outside the safe fence, ignore this goal!");
    return;
  }
  ++wpt_id_;
  ROS_INFO("Received goal: %f, %f, %f", p.x, p.y, p.z);
  if (planNextWaypoint(goal, true)) {
    last_target_change_time_ = ros::Time::now().toSec();
    have_trigger_ = true;
  }
}

void DiffReplanFSM::softStop() {
  const auto& local = planner_manager_->traj_.local_traj;
  const auto& limits = planner_manager_->pp_;
  const double now = ros::Time::now().toSec();
  const bool moving = exec_state_ == EXEC_TRAJ || exec_state_ == REPLAN_TRAJ ||
                      exec_state_ == SOFT_STOP;
  changeFSMExecState(SOFT_STOP, "STOP");
  have_target_ = have_trigger_ = have_new_target_ = touch_goal_ = false;
  replan_fail_count_ = 0;

  poly_traj::Trajectory brake;
  if (moving && curve_brake::build(local.traj, now - local.start_time,
                                 limits.max_vel_ * (1. + limits.feasibility_tolerance_),
                                 limits.max_acc_, brake)) {
    planner_manager_->traj_.setLocalTraj(brake, {}, now);
    publishExecution(true, false);
    ROS_INFO("[soft_stop] action=%lu curve_brake duration=%.3f",
             static_cast<unsigned long>(action_.action_id), local.duration);
  } else {
    callEmergencyStop(odom_pos_);
    changeFSMExecState(WAIT_TARGET, "STATIONARY_HOLD");
    ROS_INFO("[soft_stop] action=%lu stationary_hold", static_cast<unsigned long>(action_.action_id));
  }
}

void DiffReplanFSM::publishExecution(bool final_segment, bool stationary) {
  auto execution = action_;
  execution.final_segment = final_segment;
  execution.stationary_hold = stationary;
  if (stationary) execution.yaw_policy = Motion::HOLD;
  if (execution.motion_kind == Motion::NAVIGATE) {
    execution.target.x = final_goal_.x();
    execution.target.y = final_goal_.y();
    execution.target.z = final_goal_.z();
  }
  traj_utils::MINCOTraj broadcast;
  polyTraj2ROSMsg(execution.trajectory, broadcast);
  execution_pub_.publish(execution);
  // Preserve the original trajectory topics for visualization and swarm consumers.
  poly_traj_pub_.publish(execution.trajectory);
  broadcast_ploytraj_pub_.publish(broadcast);
}

}  // namespace diff_planner
