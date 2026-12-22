#pragma once

#include "diff_exec/exec_fsm/return_history.hpp"
#include "diff_exec/sensors/sensor_fusion.hpp"

#include <cmath>
#include <cstdint>
#include <optional>
#include <string>

#include <opencv2/core/mat.hpp>
#include <ros/time.h>
#include <diff_exec/MotionCommand.h>
#include <diff_exec/MotionStatus.h>

namespace diff_exec::ros1 {

using MotionCommand = diff_exec::MotionCommand;
using MotionStatus = diff_exec::MotionStatus;

constexpr int kCommandTypeWait = 0;

constexpr int kExecStateInit = 0;
constexpr int kExecStateWaitForMission = 1;
constexpr int kExecStatePlan = 2;
constexpr int kExecStatePublish = 3;
constexpr int kExecStateWaitActionFinish = 4;
constexpr int kExecStateEgoFinish = 8;

constexpr int kCommandStatusRunning = 0;
constexpr int kCommandStatusMissionDone = 1;
constexpr int kCommandStatusAdvanceReady = 2;
constexpr double kCompletionPoseTimeout = 8.0;
constexpr double kPostApproachFrameTimeout = 4.0;
constexpr double kPostAlignYawTolerance = 5.0 * M_PI / 180.0;

constexpr int kPx4ManualCtrl = 1;
constexpr int kPx4AutoHover = 2;
constexpr int kPx4CommandCtrl = 3;
constexpr int kPx4AutoTakeoff = 4;
constexpr int kPx4AutoLand = 5;

struct VlnFsmConfig {
  diff_exec::ros1::SensorFusionConfig base;
  std::string variant = "real";
  std::string output_mode = "2d";
  std::string request_topic = "/exec/input/request";
  std::string result_topic = "/exec/output/result";
  std::string model_url = "http://127.0.0.1:2230/v1";
  double inference_timeout = 5.0;
  double text_planning_timeout = 30.0;
  std::string grounding_mode = "bbox_or_false";
  bool model_warmup_enabled = true;
  double model_warmup_timeout = 6.0;
  double minimum_action_wait = 0.2;
  double motion_feedback_timeout = 70.0;
  double safe_distance = 0.8;
  bool minimum_height_enabled = false;
  double minimum_height = 0.8;
  bool maximum_height_enabled = false;
  double maximum_height = 2.0;
  int top_confirmation_frames = 3;
  int top_max_attempts = 5;
  double top_timeout = 15.0;
  double top_max_variation = 0.10;
  double top_association_distance = 0.40;
  double search_success_distance = 0.3;
  double back_percent = 0.3;
  double allow_min_depth = 0.45;
  double back_distance = 0.4;
  double inflate_safe_distance = 0.2;
  double backoff_primary_weight = 0.7;
  double backoff_secondary_weight = 0.35;
  double side_distance = 0.7;
  double forward_distance = 0.0;
  bool stable = false;
  double stable_height = 1.0;
  double yaw_step_deg = 40.0;
  double maximum_yaw_search = 20.0;
  int maximum_z_search = 1;
  double climb_step_m = 0.6;
  double reacquire_interval = 1.0;
  double overdepth_loop_distance = 5.0;
  double control_state_timeout = 2.0;
  double control_ready_hold = 0.5;
  bool takeoff_state_checks_enabled = false;
  double takeoff_command_quiet = 0.6;
  double takeoff_accept_timeout = 3.0;
  double takeoff_complete_timeout = 25.0;
  double land_hover_timeout = 8.0;
  double land_accept_timeout = 3.0;
  double land_complete_timeout = 60.0;
};

// The scheduler uses these phases, never the legacy monitor codes.
enum class FsmState {
  Init,
  Idle,
  TextQueued,
  TextPlanning,
  WaitStop,
  WaitStart,
  PlanCommand,
  GroundSearch,
  Search,
  WaitFreshFrame,
  ConfirmTop,
  Approach,
  Handover,
  WaitAction,
  ActionSucceeded,
  CompleteAction,
  Flight,
};

enum class StopUpdate { Keep, Install, Clear };

// STOP and several search transitions retain the last monitor value.
enum class MonitorUpdate {
  Keep,
  Init,
  WaitMission,
  Plan,
  Publish,
  WaitActionFinish,
  EgoFinish,
};

enum class TargetSource { Direct, AfterStop, ConfirmedTop };

enum class CompletionMode {
  CompleteCommand,
  ReplanCommand,
  ReacquireSearch,
  BeginReturnTravel,
  ReturnTravel,
  TargetTravel,
};

enum class FlightOperation {
  None,
  TakeoffWaitSoftStop,
  TakeoffWaitQuiet,
  TakeoffWaitAccepted,
  TakeoffWaitHover,
  LandWaitSoftStop,
  LandWaitHover,
  LandWaitAccepted,
  LandWaitComplete,
};

struct FsmPhase {
  FsmState state;
  FlightOperation flight = FlightOperation::None;
};

struct ActiveAction {
  std::uint64_t action_id = 0;
  CompletionMode completion = CompletionMode::CompleteCommand;
  ros::WallTime started_wall;
  diff_exec::Pose6 target{};
  std::optional<diff_exec::Pose6> align_target;
  std::optional<double> explicit_align_yaw;
  std::optional<diff_exec::Pose6> return_target;
  std::optional<double> minimum_above_z;
  std::optional<ReturnHistory::RecordId> record_id;
  int task_generation = 0;
};

struct VisualQuestion {
  std::string id;
  std::string question;
  cv::Mat image;
};

// Flight state descriptions shared by flight_operations.cpp and the task lifecycle.
std::string px4StateLabel(int state);
std::string mavrosStatusSuffix(
    bool state_fresh,
    bool connected,
    bool armed,
    const std::string& mode,
    bool extended_state_fresh,
    int landed_state);

}  // namespace diff_exec::ros1
