#include "diff_vln/vln_fsm/state_machine.hpp"

#include "diff_vln/algorithms/motion_waypoints.hpp"
#include "diff_vln/inference/operator_commands.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <exception>
#include <utility>

namespace diff_vln::ros1 {

ObjectKey ObjectKey::fromName(const std::string& name) {
  auto value = diff_vln::clean_native_object_name(name);
  std::transform(value.begin(), value.end(), value.begin(), [](unsigned char c) {
    return static_cast<char>(std::tolower(c));
  });
  return ObjectKey(std::move(value));
}

void DiffVlnFsm::recordCommand(
    const diff_vln::ParsedCommand& command,
    const diff_vln::Pose6& target,
    const std::optional<diff_vln::Pose6>& object,
    int expected_generation) {
  recordPreparedCommand(ReturnHistory::prepare(command), target, object, expected_generation);
}

void DiffVlnFsm::recordPreparedCommand(
    ReturnHistory::RecordSpec spec,
    const diff_vln::Pose6& target,
    const std::optional<diff_vln::Pose6>& object,
    int expected_generation) {
  std::lock_guard<std::mutex> guard(lock_);
  if (expected_generation >= 0 &&
      expected_generation != task_generation_) return;
  history_.append(std::move(spec), target, object, task_generation_);
}

void DiffVlnFsm::executePlanning(int planning_generation) {
  try {
    planCurrentCommand();
  } catch (const std::exception& error) {
    ROS_ERROR(
        "[diff-vln-fsm] command planning failed; current command "
        "will be ended safely: %s",
        error.what());
    failCurrentTask(
        planning_generation,
        "[任务失败] 指令规划异常，未继续发送飞行动作");
  } catch (...) {
    ROS_ERROR(
        "[diff-vln-fsm] command planning failed with an unknown "
        "error; current command will be ended safely");
    failCurrentTask(
        planning_generation,
        "[任务失败] 指令规划发生未知异常，未继续发送飞行动作");
  }
}

void DiffVlnFsm::planCurrentCommand() {
  diff_vln::ParsedCommand command;
  int generation = 0;
  FsmState phase;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (commands_.empty()) return;
    command = commands_.front();
    phase = logicalPhaseLocked().state;
    generation = task_generation_;
  }
  std::optional<FrameMeta> meta;
  base_policy_.withFrame([&](const FrameView* frame) {
    if (!frame) {
      ROS_WARN_THROTTLE(1.0, "[diff-vln-fsm] waiting for synchronized sensors");
      return;
    }
    {
      std::lock_guard<std::mutex> guard(lock_);
      if (generation != task_generation_ || commands_.empty()) return;
      if (!origin_.has_value()) origin_ = frame->current_state;
    }
    if (phase == FsmState::PlanCommand) {
      meta = frame->meta();
    } else {
      execSearch(command, *frame, generation);
    }
  });
  if (meta) execPlanCommand(command, *meta, generation);
}

void DiffVlnFsm::execPlanCommand(
    const diff_vln::ParsedCommand& command, const FrameMeta& meta, int generation) {
  using diff_vln::CommandKind;
  if (command.kind == CommandKind::EmergencyStop) {
    enterEmergencyStop("parsed command");
  } else if (command.kind == CommandKind::Takeoff) {
    auto takeoff_pose = meta.current_state;
    takeoff_pose[2] += 1.0;
    {
      std::lock_guard<std::mutex> guard(lock_);
      if (generation != task_generation_) return;
      origin_ = takeoff_pose;
    }
    recordCommand(command, takeoff_pose, std::nullopt, generation);
    startFlightOperation(FlightOperation::TakeoffWaitSoftStop, generation);
  } else if (command.kind == CommandKind::Landing) {
    recordCommand(command, meta.current_state, std::nullopt, generation);
    startFlightOperation(FlightOperation::LandWaitSoftStop, generation);
  } else if (command.kind == CommandKind::Rotation) {
    planRotation(command, generation);
  } else if (command.kind == CommandKind::Translation) {
    planTranslation(command, generation);
  } else if (command.kind == CommandKind::Return) {
    planReturn(command, generation);
  }
}

void DiffVlnFsm::planRotation(
    const diff_vln::ParsedCommand& command,
    int generation) {
  const auto latest = base_policy_.latestOdometry();
  if (!latest.has_value()) {
    ROS_WARN_THROTTLE(2.0, "[diff-vln-fsm] waiting for fresh rotation odometry");
    return;
  }
  auto waypoint = latest->pose;
  waypoint[3] = 0.0;
  waypoint[4] = 0.0;
  waypoint[5] += command.yaw_delta_degrees * M_PI / 180.0;
  recordCommand(command, waypoint, std::nullopt, generation);
  publishAction(
      waypoint, false, {}, CompletionMode::CompleteCommand,
      generation, false, std::nullopt, true);
}

void DiffVlnFsm::planTranslation(
    const diff_vln::ParsedCommand& command,
    int generation) {
  const auto latest = base_policy_.latestOdometry();
  if (!latest.has_value()) {
    ROS_WARN_THROTTLE(2.0, "[diff-vln-fsm] waiting for fresh translation odometry");
    return;
  }
  bool stable = false;
  double stable_height = 0.0;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (generation != task_generation_) return;
    stable = config_.stable;
    stable_height = config_.stable_height;
  }
  const auto result = diff_vln::translation_waypoint(
      latest->pose, command.move_direction,
      command.distance.value_or(0.0), command.yaw_delta_degrees,
      command.nav_mode, command.side, command.clock_hour,
      stable, stable_height);
  if (!result.has_value()) {
    ROS_WARN("[diff-vln-fsm] invalid translation command: %s",
             command.raw.c_str());
    finishCurrentCommand(generation);
    return;
  }
  if (!navigationHeightAllowed(result->waypoint[2], generation)) return;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (generation != task_generation_) return;
    config_.stable_height = result->stable_height;
  }
  recordCommand(command, result->waypoint, std::nullopt, generation);
  publishAction(
      result->waypoint, false, {}, CompletionMode::CompleteCommand,
      generation);
}

void DiffVlnFsm::planReturn(const diff_vln::ParsedCommand& command, int generation) {
  const auto current = base_policy_.latestOdometry();
  auto spec = ReturnHistory::prepare(command);
  std::optional<diff_vln::Pose6> target;
  std::optional<diff_vln::Pose6> align_target;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (generation != task_generation_) return;
    if (command.return_target == "origin") {
      target = origin_;
    } else if (command.return_target == "previous") {
      // Do not advance the history cursor without a pose for dispatch.
      if (current) target = history_.takePrevious();
      if (!target) target = origin_;
    } else if (const auto match = history_.latestObject(spec)) {
      target = match->pose;
      align_target = match->object_pose;
    }
  }
  if (!target && command.return_target == "object") {
    failCurrentTask(generation, "[返回失败] 没有找到该物体的已完成位置记录：" + command.object_name);
    return;
  }
  if (!current) return failCurrentTask(generation, "[返回失败] 缺少新鲜里程计");
  if (!target.has_value()) {
    // resolve_return_plan() used this same fallback when no process record
    // matched, so preserve it rather than silently dropping the command.
    target = diff_vln::Pose6{0.0, 0.0, 1.0, 0.0, 0.0, 0.0};
    ROS_WARN(
        "[diff-vln-fsm] return target not recorded; using default origin");
  }
  recordPreparedCommand(std::move(spec), *target, align_target, generation);
  const auto& pose = current->pose;
  const double dx = (*target)[0] - pose[0], dy = (*target)[1] - pose[1];
  if (std::hypot(dx, dy) > config_.search_success_distance) {
    const double bearing = std::atan2(dy, dx);
    if (std::abs(diff_vln::angular_diff(bearing, pose[5])) > M_PI / 2.0) {
      if (!navigationHeightAllowed((*target)[2], generation)) return;
      // Turn toward the recorded position. Keep the object for alignment on arrival.
      const Pose6 turn{pose[0], pose[1], pose[2], 0.0, 0.0, bearing};
      if (!publishAction(turn, false, align_target, CompletionMode::BeginReturnTravel,
                         generation, align_target.has_value(), std::nullopt, true, std::nullopt, *target))
        failCurrentTask(generation, "[返回失败] 未能下发预转向");
      return;
    }
  }
  publishReturnTravel(*target, align_target, *current, generation);
}

void DiffVlnFsm::publishReturnTravel(
    Pose6 target, const std::optional<Pose6>& align_target,
    const StampedOdometryPose& current, int generation) {
  const auto& pose = current.pose;
  const double dx = target[0] - pose[0], dy = target[1] - pose[1];
  const auto arrival_yaw = align_target ? std::nullopt : std::optional{target[5]};
  if (std::hypot(dx, dy, target[2] - pose[2]) <= config_.search_success_distance) {
    const auto align = alignmentWaypoint(pose, align_target, arrival_yaw);
    if (!align) return finishCurrentCommand(generation, {}, current);
    if (!publishAction(*align, false, {}, CompletionMode::CompleteCommand,
                       generation, false, std::nullopt, true))
      failCurrentTask(generation, "[返回失败] 未能下发朝向恢复");
    return;
  }

  target[5] = (dx != 0 || dy != 0) ? std::atan2(dy, dx) : pose[5];
  publishAction(target, false, align_target, CompletionMode::ReturnTravel,
                generation, align_target.has_value(), arrival_yaw);
}

}  // namespace diff_vln::ros1
