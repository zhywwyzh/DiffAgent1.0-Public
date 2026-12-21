#include "diff_vln/vln_fsm/state_machine.hpp"

#include "diff_vln/algorithms/geometry.hpp"
#include "diff_vln/algorithms/motion_waypoints.hpp"
#include "diff_vln/algorithms/camera_geometry.hpp"

#include <algorithm>
#include <cmath>
#include <utility>

namespace diff_vln::ros1 {
namespace {

std::optional<double> bearing_to_object(const Pose6& pose, const Pose6& object) {
  return diff_vln::compute_post_align_yaw(
      {pose[0], pose[1], pose[2]}, {object[0], object[1], object[2]},
      true, object[5], true, 0.0, false);
}

}  // namespace

std::uint64_t DiffVlnFsm::nextMotionIdLocked() {
  motion_id_ = std::max(motion_id_ + 1, ros::Time::now().toNSec());
  return motion_id_;
}

void DiffVlnFsm::requestStop() {
  std::lock_guard<std::mutex> guard(lock_);
  requestStopLocked();
}

// Install the new correlation id and the stop gate atomically with any
// action handover. Call only while holding lock_.
void DiffVlnFsm::requestStopLocked() {
  MotionCommand command;
  command.header.stamp = ros::Time::now();
  command.action_id = nextMotionIdLocked();
  command.kind = MotionCommand::STOP;
  command.yaw_policy = MotionCommand::HOLD;
  stop_id_ = command.action_id;
  stop_generation_ = task_generation_;
  changeFsmStateLocked(logicalPhaseLocked(), StopUpdate::Install);
  stop_requested_at_ = ros::WallTime::now();
  soft_stop_active_ = true;
  motion_publisher_.publish(command);
}

void DiffVlnFsm::motionStatusCallback(
    const diff_vln::MotionStatusConstPtr& message) {
  int generation = -1;
  std::string failure;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (fsm_state_ == FsmState::WaitStop && message->action_id == stop_id_ &&
        stop_generation_ == task_generation_) {
      if (message->state == MotionStatus::SUCCEEDED) {
        changeFsmStateLocked(logicalPhaseLocked(), StopUpdate::Clear);
        if (stop_completes_text_task_) {
          command_status_ = kCommandStatusMissionDone;
          stop_completes_text_task_ = false;
        }
        soft_stop_active_ = false;
        soft_stop_state_received_ = ros::WallTime::now();
        if (commands_.empty() && !pending_text_request_ && !planning_) task_outcome_ = "[已停止] 当前任务已取消，停止动作已确认且运动稳定";
      } else if (message->state == MotionStatus::FAILED || message->state == MotionStatus::CANCELLED) {
        failure = "[停止失败] " + message->reason;
      }
    } else if (action_ && action_->action_id == message->action_id) {
      if (message->state == MotionStatus::SUCCEEDED) {
        changeFsmStateLocked({FsmState::ActionSucceeded});
      } else if (message->state == MotionStatus::FAILED || message->state == MotionStatus::CANCELLED) {
        failure = "[任务失败] " + message->reason;
      }
    }
    generation = task_generation_;
  }
  if (!failure.empty()) failCurrentTask(generation, failure);
}

bool DiffVlnFsm::execWaitStopLocked(int& timeout_generation) const {
  if (!stop_requested_at_.isZero() &&
      (ros::WallTime::now() - stop_requested_at_).toSec() > 10.0) {
    timeout_generation = task_generation_;
    return false;
  }
  return true;
}

void DiffVlnFsm::execWaitActionLocked(int& timeout_generation) const {
  if ((ros::WallTime::now() - action_->started_wall).toSec() > config_.motion_feedback_timeout)
    timeout_generation = task_generation_;
}

bool DiffVlnFsm::execActionSucceededLocked() {
  const double elapsed = (ros::WallTime::now() - action_->started_wall).toSec();
  if (elapsed < config_.minimum_action_wait) return false;
  pending_completion_ = action_;
  completion_wait_started_ = ros::WallTime::now();
  action_.reset();
  changeFsmStateLocked({FsmState::CompleteAction}, StopUpdate::Keep, MonitorUpdate::EgoFinish);
  return true;
}

std::optional<Pose6> DiffVlnFsm::alignmentWaypoint(
    const Pose6& pose, const std::optional<Pose6>& align_target,
    std::optional<double> desired_yaw) {
  if (align_target) desired_yaw = bearing_to_object(pose, *align_target);
  if (!desired_yaw) return std::nullopt;
  return diff_vln::post_align_waypoint(pose, *desired_yaw, kPostAlignYawTolerance);
}

bool DiffVlnFsm::execCompleteAction(const ActiveAction& completed) {
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (completed.task_generation != task_generation_) return true;
  }
  const auto reached = base_policy_.latestOdometry();
  const bool needs_reached_pose = completed.completion != CompletionMode::ReplanCommand;
  const auto wait_or_fail = [this, &completed](const std::string& reason) {
    bool timed_out = false;
    {
      std::lock_guard<std::mutex> guard(lock_);
      if (completed.task_generation != task_generation_) return true;
      timed_out = (ros::WallTime::now() - completion_wait_started_).toSec() >
          kCompletionPoseTimeout;
    }
    if (timed_out) {
      failCurrentTask(completed.task_generation, "[任务失败] " + reason);
    } else {
      ROS_WARN_THROTTLE(2.0, "[diff-vln-fsm] %s", reason.c_str());
    }
    return timed_out;
  };
  if (needs_reached_pose && !reached.has_value()) {
    return wait_or_fail("等待新鲜里程计超时，未回填历史或发送后续转向");
  }
  if (completed.minimum_above_z && reached) {
    const auto failure = aboveArrivalFailure(completed.target, *completed.minimum_above_z, reached->pose);
    if (!failure.empty()) {
      failCurrentTask(completed.task_generation, "[任务失败] " + failure + "，未记为完成");
      return true;
    }
  }
  switch (completed.completion) {
    case CompletionMode::CompleteCommand:
      finishCurrentCommand(completed.task_generation, {}, reached, completed.record_id);
      return true;
    case CompletionMode::ReplanCommand: {
      std::lock_guard<std::mutex> guard(lock_);
      if (completed.task_generation != task_generation_) return true;
      changeFsmStateLocked({FsmState::Search}, StopUpdate::Keep, MonitorUpdate::Plan);
      return true;
    }
    case CompletionMode::ReacquireSearch: {
      std::lock_guard<std::mutex> guard(lock_);
      if (completed.task_generation != task_generation_) return true;
      yaw_steps_taken_ = 0;
      climb_steps_taken_ = 0;
      search_left_degrees_ = 0.0;
      search_right_degrees_ = 0.0;
      // The adapter confirmed arrival and actual stability. Do not interpret
      // a pre-arrival frame as a stationary search observation.
      search_frame_after_ = ros::Time::now();
      search_frame_wait_started_ = ros::WallTime::now();
      approach_frame_stamp_ = ros::Time{};
      first_mission_image_.release();
      publishNavigationProgress("[接近完成] 已到达临时接近点并停稳，获取新图像重新识别，必要时转向搜索");
      const auto next = search_frame_after_.isZero() ? FsmState::Search : FsmState::WaitFreshFrame;
      changeFsmStateLocked({next}, StopUpdate::Keep, MonitorUpdate::Plan);
      return true;
    }
    case CompletionMode::BeginReturnTravel:
      publishReturnTravel(completed.return_target.value(), completed.align_target,
                          *reached, completed.task_generation);
      return true;
    case CompletionMode::ReturnTravel:
    case CompletionMode::TargetTravel: {
      const auto align = alignmentWaypoint(
          reached->pose, completed.align_target, completed.explicit_align_yaw);
      if (align) {
        bool hover_ready = false;
        {
          std::lock_guard<std::mutex> guard(lock_);
          if (completed.task_generation != task_generation_) return true;
          hover_ready = freshLocked(px4_state_received_, ros::WallTime::now()) &&
              px4_state_ == kPx4AutoHover && !soft_stop_active_;
        }
        if (!hover_ready) {
          return wait_or_fail("等待上一轨迹退出并进入悬停超时，未发送补转向");
        }
        if (publishAction(
            *align, false, {}, CompletionMode::CompleteCommand,
            completed.task_generation, false, std::nullopt, true)) return true;
        return wait_or_fail("补转向等待新鲜里程计超时");
      }
      finishCurrentCommand(completed.task_generation, {}, reached, completed.record_id);
      return true;
    }
  }
  return true;
}

bool DiffVlnFsm::publishAction(
    diff_vln::Pose6 target,
    bool visible,
    std::optional<diff_vln::Pose6> object,
    CompletionMode completion,
    int expected_generation,
    bool align_to_object,
    std::optional<double> explicit_align_yaw,
    bool yaw_only,
    std::optional<double> minimum_above_z,
    std::optional<diff_vln::Pose6> return_target) {
  if (yaw_only) {
    const auto latest = base_policy_.latestOdometry();
    if (!latest) return false;
    std::copy_n(latest->pose.begin(), 3, target.begin());
  } else {
    // Shared final gate for navigation, returns, translations and search rise.
    // Pure rotation and correlated STOP deliberately retain actual altitude.
    if (!navigationHeightAllowed(target[2], expected_generation)) return false;
  }
  const auto align_target = align_to_object ? object : std::nullopt;
  const auto quaternion = diff_vln::euler_to_quaternion(
      target[3], target[4], target[5]);
  quadrotor_msgs::VlnResult message;
  message.header.stamp = base_policy_.frameStamp();
  if (message.header.stamp.isZero()) message.header.stamp = ros::Time::now();
  message.header.frame_id = config_.base.point_cloud_frame;
  message.visible = visible;
  message.target_pose.position.x = target[0];
  message.target_pose.position.y = target[1];
  message.target_pose.position.z = target[2];
  message.target_pose.orientation.x = quaternion[0];
  message.target_pose.orientation.y = quaternion[1];
  message.target_pose.orientation.z = quaternion[2];
  message.target_pose.orientation.w = quaternion[3];
  if (object.has_value()) {
    const auto object_quaternion = diff_vln::euler_to_quaternion(
        object->at(3), object->at(4), object->at(5));
    message.object_pose.position.x = object->at(0);
    message.object_pose.position.y = object->at(1);
    message.object_pose.position.z = object->at(2);
    message.object_pose.orientation.x = object_quaternion[0];
    message.object_pose.orientation.y = object_quaternion[1];
    message.object_pose.orientation.z = object_quaternion[2];
    message.object_pose.orientation.w = object_quaternion[3];
  } else {
    // Keep an absent object_pose at the ROS
    // message default (zero position, identity orientation).
    message.object_pose.orientation.w = 1.0;
  }
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (expected_generation >= 0 &&
        expected_generation != task_generation_) return false;
    if (fsm_state_ == FsmState::WaitStop) return false;
    changeFsmStateLocked(logicalPhaseLocked(), StopUpdate::Keep, MonitorUpdate::Publish);
    ActiveAction action;
    action.action_id = nextMotionIdLocked();
    action.completion = completion;
    action.started_wall = ros::WallTime::now();
    action.target = target;
    action.align_target = align_target;
    action.explicit_align_yaw = explicit_align_yaw;
    action.return_target = return_target;
    action.minimum_above_z = minimum_above_z;
    action.record_id = history_.currentId();
    action.task_generation = task_generation_;
    action_ = std::move(action);
    execPublishLocked(message, yaw_only);
  }
  ROS_INFO(
      "[diff-vln-fsm] waypoint=(%.2f, %.2f, %.2f, yaw=%.2f)",
      target[0], target[1], target[2], target[5]);
  return true;
}

void DiffVlnFsm::execPublishLocked(const quadrotor_msgs::VlnResult& message, bool yaw_only) {
  // Keep the generation check and publication atomic with respect to a
  // prompt override so a stale planning result cannot be published after
  // the replacement task has been installed.
  MotionCommand command;
  command.header.stamp = ros::Time::now();
  command.header.frame_id = config_.base.point_cloud_frame;
  command.action_id = action_->action_id;
  command.kind = yaw_only ? MotionCommand::ROTATE : MotionCommand::NAVIGATE;
  if (yaw_only)
    command.yaw_policy = MotionCommand::ALIGN_AT_END;
  else if (action_->completion == CompletionMode::ReacquireSearch ||
           action_->completion == CompletionMode::TargetTravel ||
           action_->completion == CompletionMode::ReturnTravel)
    command.yaw_policy = MotionCommand::APPROACH;
  else
    command.yaw_policy = MotionCommand::HOLD;
  command.target_pose = message.target_pose;
  motion_publisher_.publish(command);
  // Preserve VlnResult for diagnostics; the adapter never subscribes to it.
  result_publisher_.publish(message);
  // Only a temporary approach triggers visual reacquisition.
  const auto next = action_->completion == CompletionMode::ReacquireSearch
      ? FsmState::Approach : FsmState::WaitAction;
  changeFsmStateLocked({next}, StopUpdate::Keep, MonitorUpdate::WaitActionFinish);
}

}  // namespace diff_vln::ros1
