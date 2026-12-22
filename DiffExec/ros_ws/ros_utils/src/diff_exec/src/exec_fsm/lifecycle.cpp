#include "diff_exec/exec_fsm/state_machine.hpp"

#include <sstream>

namespace diff_exec::ros1 {

FsmPhase DiffExecFsm::logicalPhaseLocked() const {
  return {fsm_state_ == FsmState::WaitStop ? after_stop_state_ : fsm_state_,
          flight_operation_};
}

FsmState DiffExecFsm::baseStateLocked() const {
  return sensors_ready_.load(std::memory_order_acquire) ? FsmState::Idle : FsmState::Init;
}

// A STOP suspends one logical phase. A replacement updates that phase even
// when a previous STOP is outstanding. The caller owns lock_ and the payloads.
void DiffExecFsm::changeFsmStateLocked(
    FsmPhase next, StopUpdate stop, MonitorUpdate monitor) {
  const bool waiting = stop == StopUpdate::Install ||
      (stop == StopUpdate::Keep && fsm_state_ == FsmState::WaitStop);
  if (waiting) after_stop_state_ = next.state;
  fsm_state_ = waiting ? FsmState::WaitStop : next.state;
  flight_operation_ = next.flight;
  exec_state_ = legacyExecState(monitor);
}

void DiffExecFsm::execIdleLocked() {
  // A request may have arrived since the text phase of this tick.
  planning_ = false;
  changeFsmStateLocked(logicalPhaseLocked(), StopUpdate::Keep, MonitorUpdate::WaitMission);
}

void DiffExecFsm::execWaitStartLocked() {
  const auto kind = commands_.front().kind;
  const bool search = kind == CommandKind::Search || kind == CommandKind::Unknown;
  changeFsmStateLocked({search ? FsmState::Search : FsmState::PlanCommand});
}

bool DiffExecFsm::inspectWorkerDeadlines() {
  int stop_timeout_generation = -1;
  int feedback_timeout_generation = -1;
  int frame_timeout_generation = -1;
  int top_timeout_generation = -1;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (!top_wait_started_.isZero() &&
        (ros::WallTime::now() - top_wait_started_).toSec() > config_.top_timeout)
      top_timeout_generation = task_generation_;
    if (!search_frame_after_.isZero() &&
        (ros::WallTime::now() - search_frame_wait_started_).toSec() > kPostApproachFrameTimeout)
      frame_timeout_generation = task_generation_;
    if (action_ && logicalPhaseLocked().state != FsmState::ActionSucceeded)
      execWaitActionLocked(feedback_timeout_generation);
    if (fsm_state_ == FsmState::WaitStop && execWaitStopLocked(stop_timeout_generation))
      return true;
  }
  if (stop_timeout_generation >= 0) {
    failCurrentTask(stop_timeout_generation,
        "[停止失败] 未收到当前停止请求的成功反馈，未放行新任务或起降");
    return true;
  }
  if (feedback_timeout_generation >= 0) {
    failCurrentTask(feedback_timeout_generation,
        "[任务失败] 动作反馈超时，未将计划位置记为已到达，旧动作已取消");
    return true;
  }
  if (frame_timeout_generation >= 0) {
    failCurrentTask(frame_timeout_generation,
        "[任务失败] 到达临时接近点后等待新图像超时，未使用旧图像发起搜索动作");
    return true;
  }
  if (top_timeout_generation >= 0) {
    failCurrentTask(top_timeout_generation,
        "[顶部估计失败] 等待有效的新观测超时，未下发上方目标");
    return true;
  }
  return false;
}

void DiffExecFsm::workerCallback(const ros::TimerEvent&) {
  if (inspectWorkerDeadlines()) return;
  if (runPendingTextPlan()) return;
  if (!sensors_ready_.load(std::memory_order_acquire)) return;

  bool advance_flight = false;
  bool need_phase_frame = false;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (worker_busy_) return;
    switch (fsm_state_) {
      case FsmState::WaitStop:
        return;
      case FsmState::Flight:
        worker_busy_ = true;
        advance_flight = true;
        break;
      case FsmState::Handover:
        need_phase_frame = commands_.front().nav_mode == "above";
        break;
      case FsmState::Approach:
        need_phase_frame = ros::WallTime::now() >= approach_next_recognition_;
        break;
      default:
        break;
    }
  }
  if (advance_flight) return execFlight();

  // Motion feedback can arrive during acquisition. Recheck the phase inside
  // handleSearchPhase and release the frame before processing the next command.
  bool phase_handled = false;
  const auto handle_phase = [this, &phase_handled](const FrameView* frame) {
    phase_handled = handleSearchPhase(frame);
  };
  if (need_phase_frame) base_policy_.withFrame(handle_phase);
  else handle_phase(nullptr);
  if (phase_handled) return;

  std::optional<ActiveAction> completed;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (worker_busy_) return;
    switch (fsm_state_) {
      case FsmState::WaitStop:
      case FsmState::WaitAction:
      case FsmState::Approach:
        return;
      case FsmState::ActionSucceeded:
        if (!execActionSucceededLocked()) return;
        [[fallthrough]];
      case FsmState::CompleteAction:
        completed = pending_completion_;
        break;
      default:
        break;
    }
    worker_busy_ = true;
  }
  if (completed && execCompleteAction(*completed)) {
    std::lock_guard<std::mutex> guard(lock_);
    if (completed->task_generation == task_generation_) pending_completion_.reset();
  }

  // Completion may have made the next search executable in this same tick.
  std::optional<int> planning_generation;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (fsm_state_ != FsmState::WaitStop && !action_ && !pending_completion_ &&
        !commands_.empty() &&
        (plan_not_before_.isZero() || ros::WallTime::now() >= plan_not_before_)) {
      switch (fsm_state_) {
        case FsmState::WaitStart:
          execWaitStartLocked();
          [[fallthrough]];
        case FsmState::PlanCommand:
        case FsmState::GroundSearch:
        case FsmState::Search:
        case FsmState::WaitFreshFrame:
        case FsmState::ConfirmTop:
          planning_ = true;
          changeFsmStateLocked(logicalPhaseLocked(), StopUpdate::Keep, MonitorUpdate::Plan);
          planning_generation = task_generation_;
          plan_not_before_ = ros::WallTime{};
          break;
        default:
          break;
      }
    } else if (!action_ && commands_.empty()) {
      execIdleLocked();
    }
  }
  if (planning_generation) executePlanning(*planning_generation);
  {
    std::lock_guard<std::mutex> guard(lock_);
    planning_ = pending_text_request_.has_value();
    worker_busy_ = false;
  }
}

void DiffExecFsm::enterEmergencyStop(const std::string& request_id) {
  std::string takeoff_stop_progress;
  {
    std::lock_guard<std::mutex> guard(lock_);
    const ros::WallTime now = ros::WallTime::now();
    const FlightOperation stopped_operation = flight_operation_;
    const bool queued_takeoff =
        !commands_.empty() &&
        commands_.front().kind == diff_exec::CommandKind::Takeoff;
    const bool takeoff_before_dispatch =
        (stopped_operation == FlightOperation::None && queued_takeoff) ||
        stopped_operation == FlightOperation::TakeoffWaitSoftStop ||
        stopped_operation == FlightOperation::TakeoffWaitQuiet;
    const bool takeoff_after_dispatch =
        (stopped_operation == FlightOperation::TakeoffWaitAccepted ||
         stopped_operation == FlightOperation::TakeoffWaitHover) &&
        !(freshLocked(px4_state_received_, now) &&
          px4_state_ == kPx4AutoHover);
    if (takeoff_before_dispatch) {
      takeoff_stop_progress =
          "[起飞已取消] takeoff 请求尚未下发，当前仅执行软制动";
    } else if (takeoff_after_dispatch) {
      std::ostringstream progress;
      progress << "[起飞任务已中止] Diff-Exec 已取消当前任务并执行软制动，"
               << "但 px4ctrl 起飞状态可能尚未复位";
      if (freshLocked(px4_state_received_, now)) {
        progress << u8"；/px4ctrl/state=" << px4StateLabel(px4_state_);
      } else {
        progress << u8"；/px4ctrl/state=状态缺失或已超时";
      }
      progress << mavrosStatusSuffix(
          freshLocked(mavros_state_received_, now), mavros_connected_,
          mavros_armed_, mavros_mode_,
          freshLocked(mavros_extended_state_received_, now),
          mavros_landed_state_);
      takeoff_stop_progress = progress.str();
    }
    ++task_generation_;
    commands_.clear();
    action_.reset();
    planning_ = false;
    resetTaskRuntimeLocked();
    history_.onEmergencyStop();
    plan_not_before_ = ros::WallTime{};
    beginTaskLocked(request_id, takeoff_stop_progress.empty()
        ? "[已取消] 当前任务已被急停请求取消" : takeoff_stop_progress);
    emergency_stop_pending_ = true;
    changeFsmStateLocked({baseStateLocked()}, StopUpdate::Keep, MonitorUpdate::WaitMission);
    requestStopLocked();
  }
  ROS_WARN("[diff-exec-fsm] emergency stop: %s", request_id.c_str());
  if (!takeoff_stop_progress.empty()) {
    publishNavigationProgress(takeoff_stop_progress);
  }
}

void DiffExecFsm::resetCommandRuntimeLocked() {
  top_wait_started_ = ros::WallTime{};
  top_frame_seen_ = top_cloud_seen_ = ros::Time{};
  top_attempts_ = top_valid_frames_ = 0;
  top_anchor_.reset();
  pending_detection_.reset();
  approach_frame_stamp_ = ros::Time{};
  approach_next_recognition_ = ros::WallTime{};
  search_frame_after_ = ros::Time{};
  search_frame_wait_started_ = ros::WallTime{};
  history_.resetCurrentCommand();
  pending_completion_.reset();
}

void DiffExecFsm::resetTaskRuntimeLocked() {
  pending_text_request_.reset();
  emergency_stop_pending_ = false;
  yaw_steps_taken_ = 0;
  climb_steps_taken_ = 0;
  search_left_degrees_ = 0.0;
  search_right_degrees_ = 0.0;
  resetCommandRuntimeLocked();
}

void DiffExecFsm::finishCurrentCommand(
    int expected_generation,
    const std::string& final_outcome,
    std::optional<diff_exec::ros1::StampedOdometryPose> reached,
    std::optional<ReturnHistory::RecordId> completed_record) {
  std::lock_guard<std::mutex> guard(lock_);
  if (expected_generation >= 0 &&
      expected_generation != task_generation_) return;
  if (reached) history_.complete(completed_record, reached->pose, task_generation_);
  if (!commands_.empty()) commands_.pop_front();
  resetCommandRuntimeLocked();
  if (commands_.empty()) {
    changeFsmStateLocked({FsmState::Idle}, StopUpdate::Keep, MonitorUpdate::WaitMission);
    finishTaskLocked(true, final_outcome.empty()
        ? "[已完成] 当前任务已结束" : final_outcome);
  } else {
    command_status_ = kCommandStatusRunning;
    const auto next = logicalPhaseLocked().state == FsmState::GroundSearch
        ? FsmState::GroundSearch : FsmState::WaitStart;
    changeFsmStateLocked({next}, StopUpdate::Keep, MonitorUpdate::Plan);
  }
}

void DiffExecFsm::failCurrentTask(
    int expected_generation, const std::string& message, bool stop_active_motion) {
  std::string progress = message;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (expected_generation >= 0 &&
        expected_generation != task_generation_) return;
    const bool needs_stop = stop_active_motion && action_.has_value();
    ++task_generation_;
    commands_.clear();
    action_.reset();
    resetTaskRuntimeLocked();
    changeFsmStateLocked({baseStateLocked()}, StopUpdate::Clear, MonitorUpdate::WaitMission);
    finishTaskLocked(false, message);
    if (needs_stop) {
      // Rejecting a replacement must not merely forget a live planner goal.
      requestStopLocked();
      progress += "；已请求通过planner停止当前动作，等待停止确认";
    }
  }
  publishNavigationProgress(progress);
}

}  // namespace diff_exec::ros1
