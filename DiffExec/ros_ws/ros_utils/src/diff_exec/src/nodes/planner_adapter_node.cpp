#include <nav_msgs/Odometry.h>
#include <ros/ros.h>
#include <std_msgs/Bool.h>
#include <std_msgs/Empty.h>
#include <diff_exec/MotionCommand.h>
#include <diff_exec/PlannerExecution.h>
#include <diff_exec/MotionStatus.h>

#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <string>

#include "diff_exec/algorithms/motion_policy.hpp"

namespace {
using Vec3 = std::array<double, 3>;
using MotionCommand = diff_exec::MotionCommand;
using MotionStatus = diff_exec::MotionStatus;
double norm(const Vec3& p) { return std::sqrt(p[0] * p[0] + p[1] * p[1] + p[2] * p[2]); }
double distance(const Vec3& a, const Vec3& b) {
  return norm({a[0] - b[0], a[1] - b[1], a[2] - b[2]});
}
bool finite(const Vec3& p) {
  return std::isfinite(p[0]) && std::isfinite(p[1]) && std::isfinite(p[2]);
}
double quaternionYaw(const geometry_msgs::Quaternion& q) {
  const double n = q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w;
  if (!std::isfinite(n) || n < 1e-12) throw std::invalid_argument("invalid orientation");
  return std::atan2(2 * (q.w * q.z + q.x * q.y) / n, 1 - 2 * (q.y * q.y + q.z * q.z) / n);
}

class DiffPlannerAdapter final {
 public:
  DiffPlannerAdapter() : private_node_("~") {
    private_node_.param<std::string>("motion_command_topic", command_topic_,
                                     "/exec/adapter/command");
    private_node_.param<std::string>("motion_status_topic", status_topic_, "/exec/adapter/status");
    private_node_.param<std::string>("odom_topic", odom_topic_, "/ekf/ekf_odom");
    private_node_.param<std::string>("planner_request_topic", request_topic_, "/exec/planner/request");
    private_node_.param<std::string>("planner_execution_topic", execution_topic_, "/exec/planner/execution");
    private_node_.param<std::string>("planner_heartbeat_topic", heartbeat_topic_,
                                     "/drone_0_traj_server/heartbeat");
    private_node_.param("position_tolerance", position_tolerance_, .30);
    private_node_.param("yaw_tolerance", yaw_tolerance_, .0872665);
    private_node_.param("velocity_tolerance", velocity_tolerance_, .15);
    private_node_.param("acceleration_tolerance", acceleration_tolerance_, .30);
    private_node_.param("yaw_rate_tolerance", yaw_rate_tolerance_, .20);
    private_node_.param("completion_hold_time", completion_hold_time_, 1.0);
    private_node_.param("min_completion_time", min_completion_time_, .50);
    private_node_.param("odom_timeout", odom_timeout_, .50);
    private_node_.param("heartbeat_timeout", heartbeat_timeout_, .50);
    private_node_.param("command_timeout", command_timeout_, 60.0);
    private_node_.param("ready_timeout", ready_timeout_, 5.0);
    private_node_.param("stop_timeout", stop_timeout_, 8.0);
    private_node_.param("trajectory_end_margin", trajectory_end_margin_, .10);
    private_node_.param("near_goal_guard_distance", near_goal_guard_distance_, .05);
    private_node_.param("soft_stop_velocity_tolerance", soft_stop_velocity_tolerance_, .12);
    private_node_.param("soft_stop_acceleration_tolerance", soft_stop_acceleration_tolerance_, .50);
    private_node_.param("soft_stop_yaw_rate_tolerance", soft_stop_yaw_rate_tolerance_, .20);
    private_node_.param("soft_stop_hold_time", soft_stop_hold_time_, .30);
    private_node_.param("acceleration_filter_alpha", acceleration_filter_alpha_, .50);
    for (double v : {position_tolerance_,
                     yaw_tolerance_,
                     velocity_tolerance_,
                     acceleration_tolerance_,
                     yaw_rate_tolerance_,
                     completion_hold_time_,
                     min_completion_time_,
                     odom_timeout_,
                     heartbeat_timeout_,
                     command_timeout_,
                     ready_timeout_,
                     stop_timeout_,
                     trajectory_end_margin_,
                     near_goal_guard_distance_,
                     soft_stop_velocity_tolerance_,
                     soft_stop_acceleration_tolerance_,
                     soft_stop_yaw_rate_tolerance_,
                     soft_stop_hold_time_})
      if (!std::isfinite(v) || v <= 0)
        throw std::invalid_argument("invalid open adapter limit/timeout");
    if (!std::isfinite(acceleration_filter_alpha_) || acceleration_filter_alpha_ < 0 ||
        acceleration_filter_alpha_ > 1)
      throw std::invalid_argument("invalid open adapter braking/filter parameters");
    request_pub_ = node_.advertise<diff_exec::PlannerExecution>(request_topic_, 10);
    status_pub_ = node_.advertise<MotionStatus>(status_topic_, 20);
    soft_stop_state_pub_ =
        node_.advertise<std_msgs::Bool>("/exec/adapter/soft_stop_active", 1, true);
    publishStopping(false);
    command_sub_ =
        node_.subscribe(command_topic_, 20, &DiffPlannerAdapter::commandCallback, this);
    odom_sub_ = node_.subscribe(odom_topic_, 50, &DiffPlannerAdapter::odomCallback, this,
                                ros::TransportHints().tcpNoDelay());
    trajectory_sub_ = node_.subscribe(execution_topic_, 50,
                                      &DiffPlannerAdapter::trajectoryCallback, this);
    heartbeat_sub_ =
        node_.subscribe(heartbeat_topic_, 10, &DiffPlannerAdapter::heartbeatCallback, this);
    timer_ =
        node_.createTimer(ros::Duration(.05), &DiffPlannerAdapter::monitorCompletion, this);
    ROS_INFO("[diff_exec_planner_adapter] action-bound planner execution and soft stop");
  }

 private:
  bool fresh(const ros::WallTime& t, double limit) const {
    const double age = (ros::WallTime::now() - t).toSec();
    return !t.isZero() && age >= 0 && age <= limit;
  }
  bool healthy() const {
    return fresh(odom_received_, odom_timeout_) && fresh(heartbeat_received_, heartbeat_timeout_);
  }
  bool stopped() const {
    return odom_acceleration_ready_ && norm(odom_velocity_) <= soft_stop_velocity_tolerance_ &&
           odom_acceleration_norm_ <= soft_stop_acceleration_tolerance_ &&
           std::abs(odom_yaw_rate_) <= soft_stop_yaw_rate_tolerance_;
  }
  bool trajectoryActive() const {
    return trajectory_known_ && !stationary_hold_ &&
           (ros::Time::now() - trajectory_end_).toSec() < trajectory_end_margin_;
  }
  void publishStopping(bool value) {
    std_msgs::Bool m;
    m.data = value;
    soft_stop_state_pub_.publish(m);
  }
  void report(std::uint64_t id, std::uint8_t state, const std::string& reason) {
    MotionStatus m;
    m.header.stamp = ros::Time::now();
    m.action_id = id;
    m.state = state;
    m.reason = reason;
    status_pub_.publish(m);
  }
  void fail(const std::string& reason) {
    if (active_motion_command_) report(active_motion_command_->action_id, MotionStatus::FAILED, reason);
    active_motion_command_.reset();
    fault_latched_ = true;
    stable_since_ = ros::WallTime{};
    ROS_ERROR("[diff_exec_planner_adapter] %s; command discarded, explicit STOP required",
              reason.c_str());
  }
  void heartbeatCallback(const std_msgs::EmptyConstPtr&) {
    std::lock_guard<std::recursive_mutex> guard(lock_);
    heartbeat_received_ = ros::WallTime::now();
  }
  void odomCallback(const nav_msgs::OdometryConstPtr& m) {
    std::lock_guard<std::recursive_mutex> guard(lock_);
    const Vec3 p{m->pose.pose.position.x, m->pose.pose.position.y, m->pose.pose.position.z};
    const Vec3 v{m->twist.twist.linear.x, m->twist.twist.linear.y, m->twist.twist.linear.z};
    const ros::Time stamp = m->header.stamp.isZero() ? ros::Time::now() : m->header.stamp;
    if (!finite(p) || !finite(v) || !std::isfinite(m->twist.twist.angular.z) ||
        (ros::Time::now() - stamp).toSec() < -.05 ||
        (ros::Time::now() - stamp).toSec() > odom_timeout_ ||
        (odom_ready_ && !(odom_stamp_ < stamp)))
      return;
    double yaw;
    try {
      yaw = quaternionYaw(m->pose.pose.orientation);
    } catch (const std::exception&) {
      return;
    }
    if (odom_ready_) {
      const double dt = (stamp - odom_stamp_).toSec();
      if (dt > 1e-3 && dt < 1) {
        const double a = distance(v, odom_velocity_) / dt;
        odom_acceleration_norm_ = odom_acceleration_ready_ ? acceleration_filter_alpha_ * a +
                                                                 (1 - acceleration_filter_alpha_) *
                                                                     odom_acceleration_norm_
                                                           : a;
        odom_acceleration_ready_ = true;
      } else
        odom_acceleration_ready_ = false;
    }
    odom_ready_ = true;
    odom_position_ = p;
    odom_velocity_ = v;
    odom_yaw_ = yaw;
    odom_yaw_rate_ = m->twist.twist.angular.z;
    odom_stamp_ = stamp;
    odom_received_ = ros::WallTime::now();
  }
  void trajectoryCallback(const diff_exec::PlannerExecutionConstPtr& execution) {
    std::lock_guard<std::recursive_mutex> guard(lock_);
    if (!dispatched_ || !active_motion_command_ ||
        execution->action_id != active_motion_command_->action_id ||
        execution->motion_kind != active_motion_command_->kind)
      return;
    if (execution->motion_kind == MotionCommand::ROTATE) {
      trajectory_known_ = false;
      trajectory_seen_since_dispatch_ = true;
      return;
    }
    const auto* m = &execution->trajectory;
    if (m->order != 5 || m->duration.empty() || m->coef_x.size() != 6 * m->duration.size() ||
        m->coef_y.size() != m->coef_x.size() || m->coef_z.size() != m->coef_x.size())
      return;
    double duration = 0;
    for (double d : m->duration) {
      if (!std::isfinite(d) || d <= 0) return;
      duration += d;
    }
    for (const auto* c : {&m->coef_x, &m->coef_y, &m->coef_z})
      for (double v : *c)
        if (!std::isfinite(v)) return;
    if (!std::isfinite(duration) || m->start_time.isZero() ||
        (m->start_time - ros::Time::now()).toSec() > ready_timeout_)
      return;
    trajectory_known_ = true;
    trajectory_end_ = m->start_time + ros::Duration(duration);
    stationary_hold_ = execution->motion_kind == MotionCommand::STOP && execution->stationary_hold;
    trajectory_seen_since_dispatch_ = execution->final_segment;
    stable_since_ = ros::WallTime{};
    if (execution->motion_kind == MotionCommand::NAVIGATE) {
      const auto& p = execution->target;
      target_position_ = {p.x, p.y, p.z};  // Includes planner goal modifications.
    }
  }
  void commandCallback(const diff_exec::MotionCommandConstPtr& m) {
    std::lock_guard<std::recursive_mutex> guard(lock_);
    if (!m->action_id || m->action_id <= last_action_id_) return;
    last_action_id_ = m->action_id;
    const double age = (ros::Time::now() - m->header.stamp).toSec();
    if (m->kind > MotionCommand::STOP || m->header.stamp.isZero() || age < -.05 ||
        age > ready_timeout_) {
      report(m->action_id, MotionStatus::FAILED, "动作类型或时间戳无效");
      return;
    }
    if (m->kind != MotionCommand::STOP && (fault_latched_ || active_motion_command_)) {
      report(m->action_id, MotionStatus::FAILED, "必须先完成关联STOP，不能覆盖活动作");
      return;
    }
    if (active_motion_command_) report(active_motion_command_->action_id, MotionStatus::CANCELLED, "被关联STOP取消");
    active_motion_command_ = *m;
    started_ = ros::WallTime::now();
    stable_since_ = ros::WallTime{};
    dispatched_ = false;
    trajectory_seen_since_dispatch_ = false;
    if (m->kind == MotionCommand::STOP) publishStopping(true);
    report(m->action_id, MotionStatus::RUNNING, "等待新鲜里程计与planner心跳");
  }
  void dispatch() {
    const auto& m = *active_motion_command_;
    diff_exec::PlannerExecution request;
    request.action_id = m.action_id;
    request.motion_kind = m.kind;
    request.yaw_policy = m.yaw_policy;
    target_position_ = odom_position_;
    target_yaw_ = odom_yaw_;
    if (m.kind != MotionCommand::STOP) {
      const auto& p = m.target_pose.position;
      if (!finite({p.x, p.y, p.z})) {
        fail("目标位置非有限");
        return;
      }
      if (m.kind == MotionCommand::ROTATE) {
        if (trajectoryActive() || !stopped()) {
          fail("旧位置轨迹未退出或未停稳，拒绝纯转向");
          return;
        }
      } else {
        target_position_ = {p.x, p.y, p.z};
        if (distance(target_position_, odom_position_) <= near_goal_guard_distance_) {
          fail("导航目标过近，拒绝零长度位置轨迹");
          return;
        }
      }
      try {
        target_yaw_ = diff_exec::needsYawTarget(m)
            ? quaternionYaw(m.target_pose.orientation)
            : diff_exec::motionYaw(m, p.x - odom_position_[0], p.y - odom_position_[1], odom_yaw_);
      } catch (const std::exception&) {
        fail("目标朝向无效");
        return;
      }
    }
    request.target.x = target_position_[0];
    request.target.y = target_position_[1];
    request.target.z = target_position_[2];
    request.yaw_reference = target_yaw_;
    // One ordered stream. STOP asks the planner to replace its committed trajectory.
    request_pub_.publish(request);
    dispatched_ = true;
    report(m.action_id, MotionStatus::RUNNING, "动作已下发");
  }
  void monitorCompletion(const ros::TimerEvent&) {
    std::lock_guard<std::recursive_mutex> guard(lock_);
    if (!active_motion_command_) return;
    const double elapsed = (ros::WallTime::now() - started_).toSec();
    const bool stopping = active_motion_command_->kind == MotionCommand::STOP;
    if (elapsed > (stopping ? stop_timeout_ : command_timeout_)) {
      fail("动作或停止超时");
      return;
    }
    if (!healthy()) {
      stable_since_ = ros::WallTime{};
      if (dispatched_ || elapsed > ready_timeout_) fail("里程计或planner心跳失联，旧任务已丢弃");
      return;
    }
    if (!dispatched_) {
      dispatch();
      return;
    }
    const bool trajectory_finished = trajectory_seen_since_dispatch_ && !trajectoryActive();
    const bool stable =
        trajectory_finished &&
        (stopping ? stopped()
                  : elapsed >= min_completion_time_ && odom_acceleration_ready_ &&
                        distance(target_position_, odom_position_) <= position_tolerance_ &&
                        diff_exec::yawSatisfied(*active_motion_command_, target_yaw_, odom_yaw_, yaw_tolerance_) &&
                        norm(odom_velocity_) <= velocity_tolerance_ &&
                        odom_acceleration_norm_ <= acceleration_tolerance_ &&
                        std::abs(odom_yaw_rate_) <= yaw_rate_tolerance_);
    if (!stable) {
      stable_since_ = ros::WallTime{};
      return;
    }
    if (stable_since_.isZero()) {
      stable_since_ = ros::WallTime::now();
      return;
    }
    if ((ros::WallTime::now() - stable_since_).toSec() <
        (stopping ? soft_stop_hold_time_ : completion_hold_time_))
      return;
    report(active_motion_command_->action_id, MotionStatus::SUCCEEDED,
           stopping ? "制动已接管且实测稳定" : "动作已完成且实测稳定");
    if (stopping) {
      fault_latched_ = false;
      publishStopping(false);
    }
    active_motion_command_.reset();
    stable_since_ = ros::WallTime{};
  }
  ros::NodeHandle node_, private_node_;
  ros::Publisher request_pub_, status_pub_, soft_stop_state_pub_;
  ros::Subscriber command_sub_, odom_sub_, trajectory_sub_, heartbeat_sub_;
  ros::Timer timer_;
  std::recursive_mutex lock_;
  std::string command_topic_, status_topic_, odom_topic_, request_topic_,
      execution_topic_, heartbeat_topic_;
  double position_tolerance_, yaw_tolerance_, velocity_tolerance_, acceleration_tolerance_,
      yaw_rate_tolerance_, completion_hold_time_, min_completion_time_, odom_timeout_,
      heartbeat_timeout_, command_timeout_, ready_timeout_, stop_timeout_, trajectory_end_margin_,
      near_goal_guard_distance_, soft_stop_velocity_tolerance_, soft_stop_acceleration_tolerance_,
      soft_stop_yaw_rate_tolerance_, soft_stop_hold_time_, acceleration_filter_alpha_;
  std::optional<MotionCommand> active_motion_command_;
  Vec3 odom_position_{}, odom_velocity_{}, target_position_{};
  double odom_yaw_ = 0, odom_yaw_rate_ = 0, odom_acceleration_norm_ = 0, target_yaw_ = 0;
  bool odom_ready_ = false, odom_acceleration_ready_ = false, dispatched_ = false,
       trajectory_seen_since_dispatch_ = false, stationary_hold_ = false, trajectory_known_ = false,
       fault_latched_ = false;
  std::uint64_t last_action_id_ = 0;
  ros::Time odom_stamp_, trajectory_end_;
  ros::WallTime odom_received_, heartbeat_received_, started_, stable_since_;
};
}  // namespace
int main(int argc, char** argv) {
  ros::init(argc, argv, "diff_exec_planner_adapter");
  DiffPlannerAdapter adapter;
  ros::spin();
  return 0;
}
