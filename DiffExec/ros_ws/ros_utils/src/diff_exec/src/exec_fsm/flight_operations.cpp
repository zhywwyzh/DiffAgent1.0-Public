#include "diff_exec/exec_fsm/state_machine.hpp"

#include <cmath>
#include <sstream>

#include <quadrotor_msgs/TakeoffLand.h>

namespace diff_exec::ros1 {

namespace {

const char* px4StateName(int state) {
  switch (state) {
    case kPx4ManualCtrl: return "MANUAL_CTRL";
    case kPx4AutoHover: return "AUTO_HOVER";
    case kPx4CommandCtrl: return "CMD_CTRL";
    case kPx4AutoTakeoff: return "AUTO_TAKEOFF";
    case kPx4AutoLand: return "AUTO_LAND";
    default: return "UNKNOWN";
  }
}

std::string px4StateDescription(int state) {
  std::ostringstream output;
  output << state << u8"（" << px4StateName(state) << u8"）";
  return output.str();
}

const char* landedStateName(int state) {
  switch (state) {
    case mavros_msgs::ExtendedState::LANDED_STATE_ON_GROUND:
      return "ON_GROUND";
    case mavros_msgs::ExtendedState::LANDED_STATE_IN_AIR:
      return "IN_AIR";
    case mavros_msgs::ExtendedState::LANDED_STATE_TAKEOFF:
      return "TAKEOFF";
    case mavros_msgs::ExtendedState::LANDED_STATE_LANDING:
      return "LANDING";
    default:
      return "UNDEFINED";
  }
}

std::string landedStateDescription(int state) {
  std::ostringstream output;
  output << landedStateName(state) << '(' << state << ')';
  return output.str();
}

}  // namespace

std::string px4StateLabel(int state) {
  std::ostringstream output;
  output << px4StateName(state) << '(' << state << ')';
  return output.str();
}

std::string mavrosStatusSuffix(
    bool state_fresh,
    bool connected,
    bool armed,
    const std::string& mode,
    bool extended_state_fresh,
    int landed_state) {
  if (!state_fresh && !extended_state_fresh) return {};
  std::ostringstream output;
  output << u8"；MAVROS: ";
  bool has_field = false;
  if (state_fresh) {
    output << "connected=" << (connected ? "true" : "false")
           << ", armed=" << (armed ? "true" : "false")
           << ", mode=" << (mode.empty() ? "UNKNOWN" : mode);
    has_field = true;
  }
  if (extended_state_fresh) {
    if (has_field) output << ", ";
    output << "landed=" << landedStateDescription(landed_state);
  }
  return output.str();
}

namespace {

std::string takeoffStateConflictMessage(
    const std::string& prefix,
    int px4_state,
    bool mavros_state_fresh,
    bool mavros_connected,
    bool mavros_armed,
    const std::string& mavros_mode,
    bool extended_state_fresh,
    int landed_state) {
  std::ostringstream output;
  output << prefix << " /px4ctrl/state=" << px4StateLabel(px4_state);
  switch (px4_state) {
    case kPx4AutoHover:
      output << u8"，飞机当前处于机载悬停状态";
      break;
    case kPx4CommandCtrl:
      output << u8"，飞机当前处于指令控制状态";
      break;
    case kPx4AutoTakeoff:
      output << u8"，上一轮起飞仍在进行或尚未复位";
      break;
    case kPx4AutoLand:
      output << u8"，飞机当前正在自动降落";
      break;
    default:
      output << u8"，当前不满足 MANUAL_CTRL(1) 起飞条件";
      break;
  }
  output << u8"，takeoff 指令未发送"
         << mavrosStatusSuffix(
                mavros_state_fresh, mavros_connected, mavros_armed,
                mavros_mode, extended_state_fresh, landed_state);
  return output.str();
}

bool px4AllowsAutonomousCommand(int state) {
  return state == kPx4AutoHover || state == kPx4CommandCtrl;
}

}  // namespace

bool DiffExecFsm::freshLocked(const ros::WallTime& received, const ros::WallTime& now) const {
  return !received.isZero() &&
      (now - received).toSec() <= config_.control_state_timeout;
}

bool DiffExecFsm::rcAutonomySwitchesReadyLocked() const {
  return rc_channels_.size() >= 6 &&
      rc_channels_[4] >= 1800 && rc_channels_[5] >= 1800;
}

bool DiffExecFsm::rcSticksCenteredLocked() const {
  if (rc_channels_.size() < 4) return false;
  const auto centered = [this](std::size_t index, int tolerance) {
    return std::abs(static_cast<int>(rc_channels_[index]) - 1500) <= tolerance;
  };
  return centered(0, 50) && centered(1, 50) && centered(2, 100) &&
      centered(3, 50);
}

bool DiffExecFsm::rcReadyLocked() const {
  return rcAutonomySwitchesReadyLocked() && rcSticksCenteredLocked();
}

bool DiffExecFsm::autonomousControlValuesReadyLocked() const {
  return mavros_connected_ && mavros_armed_ && mavros_mode_ == "OFFBOARD" &&
      px4AllowsAutonomousCommand(px4_state_) && rcReadyLocked();
}

void DiffExecFsm::refreshControlReadyLocked(const ros::WallTime& now) {
  // Topic freshness is checked when admitting each command, but must not
  // reset the continuous-ready timer: a low-rate topic arriving just over
  // the freshness boundary does not mean the underlying control state
  // changed. Only actual MAVROS/px4ctrl/RC values reset this timer.
  if (autonomousControlValuesReadyLocked()) {
    if (control_ready_since_.isZero()) control_ready_since_ = now;
  } else {
    control_ready_since_ = ros::WallTime{};
  }
}

void DiffExecFsm::px4StateCallback(const quadrotor_msgs::Px4ctrlStateConstPtr& message) {
  const ros::WallTime now = ros::WallTime::now();
  std::lock_guard<std::mutex> guard(lock_);
  px4_state_ = message->state;
  px4_state_received_ = now;
  refreshControlReadyLocked(now);
}

void DiffExecFsm::mavrosStateCallback(const mavros_msgs::StateConstPtr& message) {
  const ros::WallTime now = ros::WallTime::now();
  std::lock_guard<std::mutex> guard(lock_);
  mavros_connected_ = message->connected;
  mavros_armed_ = message->armed;
  mavros_mode_ = message->mode;
  mavros_state_received_ = now;
  refreshControlReadyLocked(now);
}

void DiffExecFsm::mavrosExtendedStateCallback(
    const mavros_msgs::ExtendedStateConstPtr& message) {
  std::lock_guard<std::mutex> guard(lock_);
  mavros_landed_state_ = message->landed_state;
  mavros_extended_state_received_ = ros::WallTime::now();
}

void DiffExecFsm::rcCallback(const mavros_msgs::RCInConstPtr& message) {
  const ros::WallTime now = ros::WallTime::now();
  std::lock_guard<std::mutex> guard(lock_);
  rc_channels_ = message->channels;
  rc_received_ = now;
  refreshControlReadyLocked(now);
}

void DiffExecFsm::softStopStateCallback(const std_msgs::BoolConstPtr& message) {
  std::lock_guard<std::mutex> guard(lock_);
  if (fsm_state_ == FsmState::WaitStop) return;
  soft_stop_active_ = message->data;
  soft_stop_state_received_ = ros::WallTime::now();
}

std::string DiffExecFsm::incomingRequestRejectionLocked(
    bool begins_with_takeoff,
    bool landing_only,
    bool all_ground_targets,
    bool& ground_perception_only) const {
  const ros::WallTime now = ros::WallTime::now();
  ground_perception_only = false;
  if (chat_busy_ && !landing_only) return "[拒绝] 视觉问答正在处理，请等待回答后再提交飞行任务；急停和降落仍可使用";
  if (begins_with_takeoff) {
    if (freshLocked(px4_state_received_, now) &&
        px4_state_ != kPx4ManualCtrl) {
      return takeoffStateConflictMessage(
          "[拒绝]", px4_state_, freshLocked(mavros_state_received_, now),
          mavros_connected_, mavros_armed_, mavros_mode_,
          freshLocked(mavros_extended_state_received_, now),
          mavros_landed_state_);
    }
    if (!config_.takeoff_state_checks_enabled) return {};
  }
  if (!freshLocked(mavros_state_received_, now)) {
    return "[拒绝] /mavros/state 状态缺失或已超时，指令未发送";
  }
  if (!mavros_connected_) {
    return "[拒绝] /mavros/state.connected=false，飞控尚未连接，指令未发送";
  }
  if (landing_only) return {};
  if (begins_with_takeoff) {
    if (!mavros_armed_) {
      return "[拒绝] 飞机尚未解锁，takeoff 指令未发送；请先打开遥控器并完成手动解锁";
    }
    return {};
  }
  if (!mavros_armed_) {
    if (all_ground_targets) {
      ground_perception_only = true;
      return {};
    }
    return "[拒绝] 飞机尚未起飞；地面仅支持目标识别测试，如需起飞请输入 takeoff";
  }
  if (!freshLocked(px4_state_received_, now)) {
    return "[拒绝] /px4ctrl/state 状态缺失或已超时，自主指令未发送";
  }
  if (!freshLocked(rc_received_, now)) {
    return "[拒绝] /mavros/rc/in 状态缺失或已超时，自主指令未发送";
  }
  if (px4_state_ == kPx4ManualCtrl) {
    return "[拒绝] 当前 px4ctrl 处于 MANUAL_CTRL（遥控器手动控制），自主导航指令未发送。请先安全悬停并切换到机载控制模式";
  }
  if (!px4AllowsAutonomousCommand(px4_state_)) {
    return "[拒绝] /px4ctrl/state=" + px4StateDescription(px4_state_) +
        "，当前仅允许 AUTO_HOVER(2) 或 CMD_CTRL(3)，自主指令未发送";
  }
  if (mavros_mode_ != "OFFBOARD") {
    return "[拒绝] /mavros/state.mode=" + mavros_mode_ +
        "，当前要求 OFFBOARD，自主指令未发送";
  }
  if (rc_channels_.size() < 6) {
    return "[拒绝] /mavros/rc/in 通道数据不完整，自主指令未发送";
  }
  if (!rcAutonomySwitchesReadyLocked()) {
    return "[拒绝] 遥控器未处于机载控制/跟随轨迹档位，自主指令未发送";
  }
  if (!rcSticksCenteredLocked()) {
    return "[拒绝] 遥控器摇杆未回中，自主指令未发送";
  }
  const bool control_ready_held = !control_ready_since_.isZero() &&
      (now - control_ready_since_).toSec() >= config_.control_ready_hold;
  if (!control_ready_held) {
    std::ostringstream message;
    message << "[拒绝] 控制状态尚未连续稳定 "
            << config_.control_ready_hold << " 秒，请稍后重试";
    return message.str();
  }
  return {};
}

void DiffExecFsm::setFlightOperationPhase(
    FlightOperation phase, int expected_generation) {
  std::lock_guard<std::mutex> guard(lock_);
  if (expected_generation != task_generation_) return;
  flight_phase_started_ = ros::WallTime::now();
  changeFsmStateLocked({FsmState::Flight, phase}, StopUpdate::Keep, MonitorUpdate::WaitActionFinish);
}

struct DiffExecFsm::FlightSnapshot {
  int generation = -1;
  double phase_elapsed = 0.0;
  double operation_elapsed = 0.0;
  bool landed_on_ground = false;
  bool soft_stop_active = false;
  bool has_soft_stop_state = false;
  bool connected = false;
  bool armed = false;
  std::string mavros_mode;
  int px4_state = 0;
  int landed_state = mavros_msgs::ExtendedState::LANDED_STATE_UNDEFINED;
  bool mavros_state_fresh = false;
  bool px4_state_fresh = false;
  bool rc_fresh = false;
  bool extended_state_fresh = false;
  bool control_fresh = false;
  bool rc_ready = false;
};

void DiffExecFsm::execFlight() {
  advanceFlightOperation();
  std::lock_guard<std::mutex> guard(lock_);
  worker_busy_ = false;
}

void DiffExecFsm::advanceFlightOperation() {
  FlightOperation operation = FlightOperation::None;
  FlightSnapshot s;
  ros::WallTime operation_started;
  ros::WallTime phase_started;
  {
    std::lock_guard<std::mutex> guard(lock_);
    operation = flight_operation_;
    s.generation = flight_operation_generation_;
    operation_started = flight_operation_started_;
    phase_started = flight_phase_started_;
    s.soft_stop_active = soft_stop_active_;
    s.has_soft_stop_state = !soft_stop_state_received_.isZero();
    s.connected = mavros_connected_;
    s.armed = mavros_armed_;
    s.mavros_mode = mavros_mode_;
    s.px4_state = px4_state_;
    s.landed_state = mavros_landed_state_;
    const ros::WallTime now = ros::WallTime::now();
    s.mavros_state_fresh = freshLocked(mavros_state_received_, now);
    s.px4_state_fresh = freshLocked(px4_state_received_, now);
    s.rc_fresh = freshLocked(rc_received_, now);
    s.extended_state_fresh =
        freshLocked(mavros_extended_state_received_, now);
    s.control_fresh = s.mavros_state_fresh && s.px4_state_fresh && s.rc_fresh;
    s.rc_ready = rcReadyLocked();
  }
  if (operation == FlightOperation::None) return;
  const bool landing_operation =
      operation == FlightOperation::LandWaitSoftStop ||
      operation == FlightOperation::LandWaitHover ||
      operation == FlightOperation::LandWaitAccepted ||
      operation == FlightOperation::LandWaitComplete;
  s.landed_on_ground = s.extended_state_fresh &&
      s.landed_state == mavros_msgs::ExtendedState::LANDED_STATE_ON_GROUND;
  const ros::WallTime now = ros::WallTime::now();
  s.phase_elapsed = (now - phase_started).toSec();
  s.operation_elapsed = (now - operation_started).toSec();

  if (landing_operation && s.mavros_state_fresh && s.connected &&
      s.landed_on_ground && !s.armed) {
    finishFlight(s, "[已完成] 飞机已落地");
    return;
  }

  switch (operation) {
    case FlightOperation::TakeoffWaitSoftStop:
      return execTakeoffWaitSoftStop(s);
    case FlightOperation::TakeoffWaitQuiet:
      return execTakeoffWaitQuiet(s);
    case FlightOperation::TakeoffWaitAccepted:
      return execTakeoffWaitAccepted(s);
    case FlightOperation::TakeoffWaitHover:
      return execTakeoffWaitHover(s);
    case FlightOperation::LandWaitSoftStop:
      return execLandWaitSoftStop(s);
    case FlightOperation::LandWaitHover:
      return execLandWaitHover(s);
    case FlightOperation::LandWaitAccepted:
      return execLandWaitAccepted(s);
    case FlightOperation::LandWaitComplete:
      return execLandWaitComplete(s);
    case FlightOperation::None:
      return;
  }
}

void DiffExecFsm::finishFlight(const FlightSnapshot& s, const std::string& message) {
  const auto reached = base_policy_.latestOdometry();
  if (reached.has_value()) {
    finishCurrentCommand(s.generation, message, reached);
  } else if (s.phase_elapsed > kCompletionPoseTimeout) {
    failCurrentTask(s.generation,
        "[任务失败] 起降状态已完成，但里程计过期，未将计划位置记为已到达");
  }
}

void DiffExecFsm::execTakeoffWaitSoftStop(const FlightSnapshot& s) {
  if (s.operation_elapsed > 10.0) {
    failCurrentTask(s.generation, "[起飞失败] 等待软制动完成超时，起飞命令未发送");
  } else if (s.has_soft_stop_state && !s.soft_stop_active) {
    setFlightOperationPhase(FlightOperation::TakeoffWaitQuiet, s.generation);
  }
}

void DiffExecFsm::execTakeoffWaitQuiet(const FlightSnapshot& s) {
  if (s.soft_stop_active) {
    setFlightOperationPhase(
        FlightOperation::TakeoffWaitSoftStop, s.generation);
    return;
  }
  if (s.phase_elapsed < config_.takeoff_command_quiet) return;
  if (s.px4_state_fresh && s.px4_state != kPx4ManualCtrl) {
    failCurrentTask(s.generation, takeoffStateConflictMessage(
        "[起飞失败]", s.px4_state, s.mavros_state_fresh,
        s.connected, s.armed, s.mavros_mode, s.extended_state_fresh,
        s.landed_state));
    return;
  }
  if (!s.px4_state_fresh &&
      !config_.takeoff_state_checks_enabled) {
    const std::string warning =
        std::string(
            "[警告] /px4ctrl/state 状态缺失或已超时；按当前配置仍将下发 "
            "takeoff，起飞安全由下游 px4ctrl/Diff-Navigation 检查") +
        mavrosStatusSuffix(
            s.mavros_state_fresh, s.connected, s.armed, s.mavros_mode,
            s.extended_state_fresh, s.landed_state);
    publishNavigationProgress(warning);
    ROS_WARN("[diff-exec-fsm] %s", warning.c_str());
  }
  if (config_.takeoff_state_checks_enabled) {
    if (!s.control_fresh || !s.connected) {
      failCurrentTask(s.generation, "[起飞失败] 飞控、px4ctrl 或遥控器状态缺失/超时，起飞命令未发送");
      return;
    }
    if (!s.armed) {
      failCurrentTask(s.generation, "[起飞失败] 飞机尚未解锁，起飞命令未发送；请重新手动解锁后再试");
      return;
    }
    if (!s.rc_ready) {
      failCurrentTask(s.generation, "[起飞失败] 请将遥控器切到机载悬停/跟随轨迹档位并将摇杆回中，然后重试");
      return;
    }
  }
  publishTakeoffLand(true, s.generation);
  publishNavigationProgress("[起飞] 起飞请求已发送，等待 px4ctrl 接受");
  setFlightOperationPhase(
      FlightOperation::TakeoffWaitAccepted, s.generation);
}

void DiffExecFsm::execTakeoffWaitAccepted(const FlightSnapshot& s) {
  if (s.px4_state_fresh && s.px4_state == kPx4AutoHover) {
    publishNavigationProgress("[起飞] 已进入机载悬停状态");
    finishFlight(s, "[已完成] 起飞完成，可以输入下一条指令");
  } else if (s.px4_state_fresh && s.px4_state == kPx4AutoTakeoff) {
    setFlightOperationPhase(FlightOperation::TakeoffWaitHover, s.generation);
  } else if (s.phase_elapsed > config_.takeoff_accept_timeout) {
    failCurrentTask(s.generation, "[起飞失败] px4ctrl 未接受起飞请求；请检查遥控器档位、摇杆回中及飞机状态");
  }
}

void DiffExecFsm::execTakeoffWaitHover(const FlightSnapshot& s) {
  if (s.px4_state_fresh && s.px4_state == kPx4AutoHover) {
    publishNavigationProgress("[起飞] 已进入机载悬停状态");
    finishFlight(s, "[已完成] 起飞完成，可以输入下一条指令");
  } else if (s.phase_elapsed > config_.takeoff_complete_timeout) {
    failCurrentTask(s.generation, "[起飞失败] 起飞过程超时，未进入机载悬停状态；请立即检查飞机状态");
  }
}

void DiffExecFsm::execLandWaitSoftStop(const FlightSnapshot& s) {
  if (s.operation_elapsed > 10.0) {
    failCurrentTask(s.generation, "[降落失败] 等待软制动完成超时，自动降落命令未发送");
  } else if (s.has_soft_stop_state && !s.soft_stop_active) {
    setFlightOperationPhase(FlightOperation::LandWaitHover, s.generation);
  }
}

void DiffExecFsm::execLandWaitHover(const FlightSnapshot& s) {
  if (s.soft_stop_active) {
    setFlightOperationPhase(FlightOperation::LandWaitSoftStop, s.generation);
    return;
  }
  if (!s.mavros_state_fresh || !s.px4_state_fresh ||
      !s.connected || !s.armed) {
    failCurrentTask(s.generation, "[降落失败] 飞控或 px4ctrl 状态异常，自动降落命令未发送");
    return;
  }
  if (s.px4_state == kPx4ManualCtrl) {
    failCurrentTask(s.generation, "[降落失败] 当前处于遥控器手动控制，请使用遥控器安全降落");
    return;
  }
  if (s.mavros_mode != "OFFBOARD") {
    failCurrentTask(s.generation, "[降落失败] 飞机尚未进入 OFFBOARD 机载控制模式，请使用遥控器安全降落");
    return;
  }
  if (s.px4_state == kPx4AutoHover) {
    publishTakeoffLand(false, s.generation);
    publishNavigationProgress("[降落] 自动降落请求已发送，等待 px4ctrl 接受");
    setFlightOperationPhase(
        FlightOperation::LandWaitAccepted, s.generation);
  } else if (s.phase_elapsed > config_.land_hover_timeout) {
    failCurrentTask(s.generation, "[降落失败] /px4ctrl/state=" +
         px4StateDescription(s.px4_state) +
         "，软制动后持续未进入 AUTO_HOVER(2)，自动降落命令未发送");
  }
}

void DiffExecFsm::execLandWaitAccepted(const FlightSnapshot& s) {
  if (s.px4_state_fresh && s.px4_state == kPx4AutoLand) {
    setFlightOperationPhase(FlightOperation::LandWaitComplete, s.generation);
  } else if (s.phase_elapsed > config_.land_accept_timeout) {
    failCurrentTask(s.generation, "[降落失败] px4ctrl 未接受自动降落请求；请使用遥控器安全降落");
  }
}

void DiffExecFsm::execLandWaitComplete(const FlightSnapshot& s) {
  if (s.px4_state_fresh && s.armed && !s.landed_on_ground &&
      (s.px4_state == kPx4ManualCtrl ||
       s.px4_state == kPx4AutoHover)) {
    failCurrentTask(s.generation, "[降落中止] 自动降落已退出，飞机仍处于解锁状态；请立即使用遥控器接管并安全降落");
  } else if (s.phase_elapsed > config_.land_complete_timeout) {
    failCurrentTask(s.generation, "[降落失败] 自动降落过程超时；请立即检查飞机并准备接管");
  }
}

void DiffExecFsm::startFlightOperation(
    FlightOperation operation, int expected_generation) {
  std::lock_guard<std::mutex> guard(lock_);
  if (expected_generation != task_generation_) return;
  flight_operation_generation_ = expected_generation;
  flight_operation_started_ = ros::WallTime::now();
  flight_phase_started_ = flight_operation_started_;
  changeFsmStateLocked({FsmState::Flight, operation}, StopUpdate::Keep, MonitorUpdate::WaitActionFinish);
}

void DiffExecFsm::publishTakeoffLand(bool takeoff, int expected_generation) {
  quadrotor_msgs::TakeoffLand message;
  message.takeoff_land_cmd = takeoff
      ? quadrotor_msgs::TakeoffLand::TAKEOFF
      : quadrotor_msgs::TakeoffLand::LAND;
  std::lock_guard<std::mutex> guard(lock_);
  if (expected_generation != task_generation_) return;
  takeoff_land_publisher_.publish(message);
}

}  // namespace diff_exec::ros1
