#pragma once

#include "diff_exec/exec_fsm/types.hpp"

#include "diff_exec/inference/text_command_planner.hpp"
#include "diff_exec/inference/vlm_client.hpp"

#include <array>
#include <atomic>
#include <cstdint>
#include <deque>
#include <mutex>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include <mavros_msgs/ExtendedState.h>
#include <mavros_msgs/RCIn.h>
#include <mavros_msgs/State.h>
#include <quadrotor_msgs/Px4ctrlState.h>
#include <quadrotor_msgs/ExecRequest.h>
#include <quadrotor_msgs/ExecResult.h>
#include <ros/ros.h>
#include <std_msgs/Bool.h>
#include <std_msgs/String.h>

namespace diff_exec::ros1 {

class DiffExecFsm final {
 public:
  // setup.cpp
  DiffExecFsm(ros::NodeHandle node, ros::NodeHandle private_node);

 private:
  // setup.cpp
  static VlnFsmConfig loadConfig(ros::NodeHandle& private_node);
  void readinessCallback(const ros::TimerEvent&);
  void execInit(const FrameView& frame);

  // lifecycle.cpp
  FsmPhase logicalPhaseLocked() const;
  FsmState baseStateLocked() const;
  void changeFsmStateLocked(FsmPhase next, StopUpdate stop = StopUpdate::Keep,
                            MonitorUpdate monitor = MonitorUpdate::Keep);
  bool inspectWorkerDeadlines();
  void execIdleLocked();
  void execWaitStartLocked();
  void workerCallback(const ros::TimerEvent&);
  void enterEmergencyStop(const std::string& request_id);
  void resetCommandRuntimeLocked();
  void resetTaskRuntimeLocked();
  void finishCurrentCommand(
      int expected_generation = -1,
      const std::string& final_outcome = {},
      std::optional<diff_exec::ros1::StampedOdometryPose> reached = std::nullopt,
      std::optional<ReturnHistory::RecordId> completed_record = std::nullopt);
  void failCurrentTask(int expected_generation, const std::string& message,
                      bool stop_active_motion = false);

  // requests.cpp
  void rejectIncomingRequest(const std::string& request_id, const std::string& reason);
  void requestCallback(const quadrotor_msgs::ExecRequestConstPtr& message);
  void acceptToolPlan(const diff_exec::TextCommandPlan& plan, int generation);
  bool runPendingTextPlan();
  void publishChatResponse(const std::string& id, bool ok, const std::string& text);
  void chatRequestCallback(const std_msgs::StringConstPtr& message);
  void chatWorkerCallback(const ros::TimerEvent&);

  // command_planning.cpp
  void recordCommand(
      const diff_exec::ParsedCommand& command,
      const diff_exec::Pose6& target,
      const std::optional<diff_exec::Pose6>& object,
      int expected_generation);
  void recordPreparedCommand(
      ReturnHistory::RecordSpec spec,
      const diff_exec::Pose6& target,
      const std::optional<diff_exec::Pose6>& object,
      int expected_generation);
  void executePlanning(int generation);
  void planCurrentCommand();
  void execPlanCommand(
      const diff_exec::ParsedCommand& command, const FrameMeta& meta, int generation);
  void planRotation(
      const diff_exec::ParsedCommand& command,
      int generation);
  void planTranslation(
      const diff_exec::ParsedCommand& command,
      int generation);
  void planReturn(const diff_exec::ParsedCommand& command, int generation);
  void publishReturnTravel(
      diff_exec::Pose6 target, const std::optional<diff_exec::Pose6>& align_target,
      const StampedOdometryPose& current, int generation);

  // target_search.cpp
  struct Located : NativeVlmObservation {
    std::optional<IndexedPoint> point;
    cv::Mat marked;
  };
  Located locate(const ParsedCommand& command, const FrameView& frame);
  bool handleSearchPhase(const FrameView* fresh_frame);
  bool execApproachLocked(const FrameView* frame);
  void execHandover(const diff_exec::ParsedCommand& command,
                    const DetectionNavigationPlan& target,
                    const FrameView* frame, int generation);
  bool execWaitFreshFrameLocked(const FrameView& frame);
  bool execConfirmTopLocked(const FrameView& frame) const;
  void execGroundSearch(const diff_exec::ParsedCommand& command,
                        const FrameView& frame, int generation,
                        const std::string& target_label);
  std::optional<diff_exec::Pose6> backoffWaypoint(const FrameView& frame) const;
  void execSearch(
      const diff_exec::ParsedCommand& command,
      const FrameView& frame,
      int generation);
  bool navigationHeightAllowed(double height, int expected_generation);
  void beginTopConfirmation(int generation, const std::optional<FrameMeta>& after);
  void observeTop(
      const diff_exec::ParsedCommand& command,
      const std::optional<diff_exec::ros1::DetectionNavigationPlan>& estimate,
      const FrameView& frame, int generation);
  std::string aboveArrivalFailure(
      const diff_exec::Pose6& target, double minimum_z,
      const diff_exec::Pose6& actual) const;
  void dispatchConfirmedTarget(
      const diff_exec::ParsedCommand& command,
      const diff_exec::ros1::DetectionNavigationPlan& plan, int generation,
      TargetSource source);

  // flight_operations.cpp
  bool freshLocked(const ros::WallTime& received, const ros::WallTime& now) const;
  bool rcAutonomySwitchesReadyLocked() const;
  bool rcSticksCenteredLocked() const;
  bool rcReadyLocked() const;
  bool autonomousControlValuesReadyLocked() const;
  void refreshControlReadyLocked(const ros::WallTime& now);
  void px4StateCallback(const quadrotor_msgs::Px4ctrlStateConstPtr& message);
  void mavrosStateCallback(const mavros_msgs::StateConstPtr& message);
  void mavrosExtendedStateCallback(
      const mavros_msgs::ExtendedStateConstPtr& message);
  void rcCallback(const mavros_msgs::RCInConstPtr& message);
  void softStopStateCallback(const std_msgs::BoolConstPtr& message);
  std::string incomingRequestRejectionLocked(
      bool begins_with_takeoff,
      bool landing_only,
      bool all_ground_targets,
      bool& ground_perception_only) const;
  void setFlightOperationPhase(
      FlightOperation phase, int expected_generation);
  struct FlightSnapshot;
  void execFlight();
  void advanceFlightOperation();
  void execTakeoffWaitSoftStop(const FlightSnapshot& s);
  void execTakeoffWaitQuiet(const FlightSnapshot& s);
  void execTakeoffWaitAccepted(const FlightSnapshot& s);
  void execTakeoffWaitHover(const FlightSnapshot& s);
  void execLandWaitSoftStop(const FlightSnapshot& s);
  void execLandWaitHover(const FlightSnapshot& s);
  void execLandWaitAccepted(const FlightSnapshot& s);
  void execLandWaitComplete(const FlightSnapshot& s);
  void finishFlight(const FlightSnapshot& s, const std::string& message);
  void startFlightOperation(
      FlightOperation operation, int expected_generation);
  void publishTakeoffLand(bool takeoff, int expected_generation);

  // motion_execution.cpp
  std::uint64_t nextMotionIdLocked();
  void requestStop();
  void requestStopLocked();
  void motionStatusCallback(
      const diff_exec::MotionStatusConstPtr& message);
  bool execWaitStopLocked(int& timeout_generation) const;
  void execWaitActionLocked(int& timeout_generation) const;
  bool execActionSucceededLocked();
  static std::optional<Pose6> alignmentWaypoint(
      const Pose6& pose, const std::optional<Pose6>& align_target,
      std::optional<double> desired_yaw);
  bool execCompleteAction(const ActiveAction& completed);
  void execPublishLocked(const quadrotor_msgs::ExecResult& message, bool yaw_only);
  bool publishAction(
      diff_exec::Pose6 target,
      bool visible,
      std::optional<diff_exec::Pose6> object,
      CompletionMode completion,
      int expected_generation,
      bool align_to_object = false,
      std::optional<double> explicit_align_yaw = std::nullopt,
      bool yaw_only = false,
      std::optional<double> minimum_above_z = std::nullopt,
      std::optional<diff_exec::Pose6> return_target = std::nullopt);

  // monitor.cpp
  int legacyExecState(MonitorUpdate update) const;
  void publishTaskEventLocked(const std::string& request_id, const char* status,
                              const std::string& outcome);
  void publishOutcomeLocked(const std::string& outcome);
  void beginTaskLocked(const std::string& request_id, const std::string& cancellation);
  void finishTaskLocked(bool success, const std::string& outcome);
  void monitorCallback(const ros::TimerEvent&);
  void publishNavigationProgress(const std::string& text);
  void publishPointCloudDebug(
      const diff_exec::ros1::DetectionNavigationPlan& plan);
  void publishPointCloudDebugFailure(const std::string& fallback);
  void publishMissionImages(const ImmutableImage& image);
  void publishIndexedImage(const cv::Mat& marked);
  void publishNavigationImage(
      const ImmutableImage& image,
      const std::array<double, 4>& bbox);

  ros::NodeHandle node_;
  VlnFsmConfig config_;
  diff_exec::ros1::SensorFusion base_policy_;
  diff_exec::VlmClient vlm_;
  ros::Subscriber request_subscriber_;
  ros::Publisher chat_response_publisher_;
  ros::Subscriber chat_subscriber_;
  ros::Timer chat_timer_;
  bool chat_busy_ = false;
  std::optional<VisualQuestion> chat_request_;
  ros::Subscriber completion_subscriber_;
  ros::Subscriber px4_state_subscriber_;
  ros::Subscriber mavros_state_subscriber_;
  ros::Subscriber mavros_extended_state_subscriber_;
  ros::Subscriber rc_subscriber_;
  ros::Subscriber soft_stop_state_subscriber_;
  ros::Publisher result_publisher_;
  ros::Publisher motion_publisher_;
  ros::Publisher takeoff_land_publisher_;
  ros::Publisher first_image_publisher_;
  ros::Publisher current_image_publisher_;
  ros::Publisher navigation_image_publisher_;
  ros::Publisher command_type_publisher_;
  ros::Publisher exec_state_publisher_;
  ros::Publisher command_status_publisher_;
  ros::Publisher command_content_publisher_;
  ros::Publisher navigation_progress_publisher_;
  ros::Publisher point_cloud_debug_publisher_;
  ros::Publisher task_outcome_publisher_;
  ros::Publisher task_event_publisher_;
  ros::Publisher finish_mission_publisher_;
  ros::Publisher finish_command_publisher_;
  ros::Publisher action_in_progress_publisher_;
  ros::Publisher if_plan_publisher_;
  ros::Timer monitor_timer_;
  ros::Timer worker_timer_;
  ros::Timer readiness_timer_;

  mutable std::mutex lock_;
  FsmState fsm_state_ = FsmState::Init;
  FsmState after_stop_state_ = FsmState::Init;  // Only active in WaitStop.
  FlightOperation flight_operation_ = FlightOperation::None;
  int exec_state_ = kExecStateInit;
  std::atomic<bool> sensors_ready_{false};
  bool model_warmup_started_ = false;
  bool emergency_stop_pending_ = false;
  std::deque<diff_exec::ParsedCommand> commands_;
  std::optional<diff_exec::TextCommandPlan> pending_text_request_;
  std::optional<std::string> active_request_id_;  // Empty ID is valid for an anonymous request.
  std::optional<ActiveAction> action_;
  std::optional<diff_exec::ros1::DetectionNavigationPlan> pending_detection_;
  ros::WallTime top_wait_started_;
  ros::Time top_frame_seen_, top_cloud_seen_;
  std::optional<diff_exec::Vec3> top_anchor_;
  int top_attempts_ = 0, top_valid_frames_ = 0;
  double top_window_min_ = 0, top_window_max_ = 0, top_peak_ = 0;
  ros::Time approach_frame_stamp_, search_frame_after_;
  ros::WallTime approach_next_recognition_;
  ros::WallTime search_frame_wait_started_;
  std::optional<ActiveAction> pending_completion_;
  ros::WallTime completion_wait_started_;
  int flight_operation_generation_ = -1;
  ros::WallTime flight_operation_started_;
  ros::WallTime flight_phase_started_;
  bool planning_ = false;
  bool worker_busy_ = false;
  ros::WallTime plan_not_before_;
  int task_generation_ = 0;
  static constexpr int command_type_ = kCommandTypeWait;
  int command_status_ = kCommandStatusRunning;
  std::string task_outcome_ = "idle";
  int px4_state_ = 0;
  ros::WallTime px4_state_received_;
  bool mavros_connected_ = false;
  bool mavros_armed_ = false;
  std::string mavros_mode_;
  ros::WallTime mavros_state_received_;
  int mavros_landed_state_ =
      mavros_msgs::ExtendedState::LANDED_STATE_UNDEFINED;
  ros::WallTime mavros_extended_state_received_;
  std::vector<std::uint16_t> rc_channels_;
  ros::WallTime rc_received_;
  ros::WallTime control_ready_since_;
  std::uint64_t motion_id_ = 0, stop_id_ = 0;
  int stop_generation_ = -1;
  ros::WallTime stop_requested_at_;
  bool soft_stop_active_ = false;
  ros::WallTime soft_stop_state_received_;
  int yaw_steps_taken_ = 0;
  int climb_steps_taken_ = 0;
  double search_left_degrees_ = 0.0;
  double search_right_degrees_ = 0.0;
  cv::Mat first_mission_image_;
  std::optional<diff_exec::Pose6> origin_;
  ReturnHistory history_;
};

}  // namespace diff_exec::ros1
