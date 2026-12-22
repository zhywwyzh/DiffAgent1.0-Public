#include <diff_exec/MotionCommand.h>
#include <diff_exec/PlannerExecution.h>
#include <optimizer/poly_traj_utils.hpp>
#include <plan_manage/yaw_integrator.h>
#include <quadrotor_msgs/PositionCommand.h>
#include <ros/ros.h>
#include <std_msgs/Empty.h>

#include <cmath>

namespace {
using Eigen::Vector3d;
using Motion = diff_exec::MotionCommand;

class TrajServer {
 public:
  explicit TrajServer(ros::NodeHandle& nh) {
    nh.getParam("traj_server/yaw_dot_max", yaw_.max_rate);
    nh.getParam("traj_server/yaw_dot_dot_max", yaw_.max_acc);
    nh.getParam("initial_yaw", yaw_.yaw);
    output_ = nh.advertise<quadrotor_msgs::PositionCommand>("/position_cmd", 50);
    execution_sub_ = nh.subscribe("execution", 10, &TrajServer::executionCallback, this);
    heartbeat_sub_ = nh.subscribe("heartbeat", 10, &TrajServer::heartbeatCallback, this);
    time_last_ = ros::Time::now();
    timer_ = nh.createTimer(ros::Duration(.01), &TrajServer::cmdCallback, this);
  }

 private:
  void heartbeatCallback(const std_msgs::EmptyConstPtr&) { heartbeat_ = ros::Time::now(); }

  void executionCallback(const diff_exec::PlannerExecutionConstPtr& execution) {
    const auto& msg = execution->trajectory;
    if (execution->motion_kind == Motion::ROTATE && !execution->stationary_hold) {
      const auto& anchor = execution->target;
      position_ = Vector3d(anchor.x, anchor.y, anchor.z);
    } else {
      if (msg.order != 5 || msg.duration.size()*6 != msg.coef_x.size()) {
        ROS_ERROR("[traj_server] Invalid trajectory order or coefficients");
        return;
      }
      poly_traj::Trajectory next;
      for (size_t i = 0; i < msg.duration.size(); ++i) {
        poly_traj::CoefficientMat c;
        for (int k = 0; k < 6; ++k) {
          const auto j = 6*i + k;
          c.col(k) << msg.coef_x[j], msg.coef_y[j], msg.coef_z[j];
        }
        next.emplace_back(msg.duration[i], c);
      }
      trajectory_ = std::move(next);
      duration_ = trajectory_.getTotalDuration();
      position_ = trajectory_.getPos(0.);
    }
    // Replace position and yaw intention together. Keep the integrator's
    // continuous reference and rate across both replans and preemption.
    execution_ = execution;
    hover_start_ = ros::Time();
  }

  void cmdCallback(const ros::TimerEvent&) {
    const auto now = ros::Time::now();
    const double dt = (now - time_last_).toSec();
    time_last_ = now;
    if (!execution_ || heartbeat_.isZero()) return;
    Vector3d v = Vector3d::Zero(), a = Vector3d::Zero(), j = Vector3d::Zero();
    if ((now - heartbeat_).toSec() > .5) {
      ROS_ERROR("[traj_server] Lost heartbeat from the planner");
      yaw_.rate = 0.;
      publish(now, v, a, j);
      execution_.reset();
      return;
    }

    const auto& x = *execution_;
    const bool rotate = x.motion_kind == Motion::ROTATE && !x.stationary_hold;
    const bool stopping = x.motion_kind == Motion::STOP || x.stationary_hold;
    bool arrived = rotate || x.stationary_hold;
    if (!rotate) {
      const double t = (now - x.trajectory.start_time).toSec();
      if (t < 0.) return;
      arrived = arrived || t >= duration_;
      position_ = trajectory_.getPos(std::min(t, duration_));
      if (!arrived) {
        v = trajectory_.getVel(t);
        a = trajectory_.getAcc(t);
        j = trajectory_.getJer(t);
      }
    }
    double desired_yaw = x.yaw_reference;
    bool track = rotate || x.yaw_policy == Motion::HOLD ||
        (x.yaw_policy == Motion::ALIGN_AT_END && arrived && x.final_segment);
    if (x.motion_kind == Motion::NAVIGATE && x.yaw_policy == Motion::APPROACH) {
      // Follow the final goal across replans and brake yaw near the XY singularity.
      const double dx = x.target.x - position_.x();
      const double dy = x.target.y - position_.y();
      track = !arrived && std::hypot(dx, dy) > 0.3;
      if (track) desired_yaw = std::atan2(dy, dx);
    }
    yaw_.step(dt, !stopping && track, desired_yaw);
    publish(now, v, a, j);

    if (!arrived || yaw_.rate != 0.) return;
    if (rotate || stopping) {
      // SO3 retains the terminal zero-derivative command in hover.
      execution_.reset();
      return;
    }
    // Preserve the existing one-second navigation endpoint hover.
    if (hover_start_.isZero()) hover_start_ = now;
    if ((now - hover_start_).toSec() >= 1.) execution_.reset();
  }

  void publish(const ros::Time& now, const Vector3d& v, const Vector3d& a, const Vector3d& j) {
    quadrotor_msgs::PositionCommand cmd;
    cmd.header.stamp = now;
    cmd.header.frame_id = "world";
    cmd.trajectory_flag = quadrotor_msgs::PositionCommand::TRAJECTORY_STATUS_READY;
    cmd.trajectory_id = execution_->trajectory.traj_id;
    cmd.position.x = position_.x();
    cmd.position.y = position_.y();
    cmd.position.z = position_.z();
    cmd.velocity.x = v.x();
    cmd.velocity.y = v.y();
    cmd.velocity.z = v.z();
    cmd.acceleration.x = a.x();
    cmd.acceleration.y = a.y();
    cmd.acceleration.z = a.z();
    cmd.jerk.x = j.x();
    cmd.jerk.y = j.y();
    cmd.jerk.z = j.z();
    cmd.yaw = yaw_.yaw;
    cmd.yaw_dot = yaw_.rate;
    output_.publish(cmd);
  }

  ros::Publisher output_;
  ros::Subscriber execution_sub_, heartbeat_sub_;
  ros::Timer timer_;
  ros::Time time_last_, heartbeat_, hover_start_;
  diff_exec::PlannerExecutionConstPtr execution_;
  poly_traj::Trajectory trajectory_;
  double duration_ = 0.;
  Vector3d position_;
  diff_planner::YawIntegrator yaw_;
};
}  // namespace

int main(int argc, char** argv) {
  ros::init(argc, argv, "traj_server");
  ros::NodeHandle nh("~");
  TrajServer server(nh);
  ros::spin();
  return 0;
}
