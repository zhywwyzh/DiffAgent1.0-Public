#include "diff_vln/vln_fsm/state_machine.hpp"

#include "diff_vln/algorithms/geometry.hpp"
#include "diff_vln/algorithms/motion_waypoints.hpp"
#include "diff_vln/algorithms/camera_geometry.hpp"
#include "diff_vln/algorithms/search_policy.hpp"

#include <algorithm>
#include <cmath>
#include <exception>
#include <iomanip>
#include <sstream>
#include <stdexcept>
#include <utility>

namespace diff_vln::ros1 {

namespace {

constexpr char kIndexedFailure[] = "[识别失败] 三维候选不足、请求失败或返回值不匹配，未下发目标";

double spatialDistance(
    const diff_vln::Pose6& left,
    const diff_vln::Pose6& right) {
  const double dx = left[0] - right[0];
  const double dy = left[1] - right[1];
  const double dz = left[2] - right[2];
  return std::sqrt(dx * dx + dy * dy + dz * dz);
}

}  // namespace

// True ends this worker tick, including when the phase is waiting for a new view.
bool DiffVlnFsm::handleSearchPhase(const FrameView* fresh_frame) {
  std::optional<diff_vln::ros1::DetectionNavigationPlan> confirmed_target;
  std::optional<diff_vln::ParsedCommand> phase_command;
  int phase_generation = -1;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (worker_busy_) return true;
    switch (fsm_state_) {
      case FsmState::WaitStop:
        return true;
      case FsmState::Handover:
        confirmed_target = std::move(pending_detection_);
        pending_detection_.reset();
        break;
      case FsmState::Approach:
        if (!execApproachLocked(fresh_frame)) return true;
        break;
      default:
        return false;
    }
    phase_command = commands_.front();
    phase_generation = task_generation_;
    worker_busy_ = planning_ = true;
  }
  try {
    if (confirmed_target) {
      execHandover(*phase_command, *confirmed_target, fresh_frame, phase_generation);
    } else {
      execSearch(*phase_command, *fresh_frame, phase_generation);
    }
  } catch (const std::exception& error) {
    ROS_ERROR("[diff-vln-fsm] approach planning failed: %s", error.what());
    failCurrentTask(phase_generation, "[任务失败] 接近或重识别处理异常，未继续下发动作");
  } catch (...) {
    failCurrentTask(phase_generation, "[任务失败] 接近或重识别发生未知异常");
  }
  std::lock_guard<std::mutex> guard(lock_);
  worker_busy_ = false;
  planning_ = pending_text_request_.has_value();
  return true;
}

bool DiffVlnFsm::execApproachLocked(const FrameView* frame) {
  if (!frame || frame->stamp.isZero() || !(approach_frame_stamp_ < frame->stamp)) return false;
  approach_frame_stamp_ = frame->stamp;
  return true;
}

void DiffVlnFsm::execHandover(
    const diff_vln::ParsedCommand& command, const DetectionNavigationPlan& target,
    const FrameView* fresh_frame, int generation) {
  if (command.nav_mode == "above") {
    beginTopConfirmation(generation,
        fresh_frame ? std::optional{fresh_frame->meta()} : std::nullopt);
    publishNavigationProgress("[制动完成] 已停稳，正在使用新观测确认上方导航位置");
  } else {
    publishNavigationProgress("[制动完成] 已实际停稳且规划器空闲，准备前往确认的目标附近");
    dispatchConfirmedTarget(command, target, generation, TargetSource::AfterStop);
  }
}

std::optional<diff_vln::Pose6> DiffVlnFsm::backoffWaypoint(const FrameView& frame) const {
  const auto obstacles = base_policy_.inflatedObstacleSnapshot();
  const diff_vln::Vec3 current{
      frame.current_state[0], frame.current_state[1], frame.current_state[2]};
  const auto near_3d = diff_vln::filter_near_points(
      obstacles, current, config_.inflate_safe_distance);
  if (!near_3d.empty()) {
    ROS_WARN_THROTTLE(
        1.0,
        "[diff-vln-fsm] safety backoff before VLN: "
        "near_inflated_points=%zu radius=%.2f",
        near_3d.size(), config_.inflate_safe_distance);
    const diff_vln::BackoffOptions options{
        config_.back_distance, config_.inflate_safe_distance,
        config_.minimum_height_enabled ? std::optional{config_.minimum_height} : std::nullopt,
        config_.maximum_height_enabled ? std::optional{config_.maximum_height} : std::nullopt,
        config_.stable ? std::optional{config_.stable_height} : std::nullopt,
        config_.backoff_primary_weight, config_.backoff_secondary_weight};
    const auto selection = diff_vln::select_directional_backoff(
        frame.current_state, near_3d, obstacles, options);
    if (selection.has_value()) return selection->waypoint;
    ROS_WARN_THROTTLE(
        1.0,
        "[diff-vln-fsm] no clear backoff sector; skip forced backoff");
    return std::nullopt;
  }

  const auto depth_decision = frame.depthBackoff(config_.allow_min_depth, config_.back_percent);
  if (!depth_decision.required) return std::nullopt;
  ROS_WARN_THROTTLE(
      1.0,
      "[diff-vln-fsm] safety backoff before VLN: "
      "close_depth_ratio=%.3f valid_points=%d",
      depth_decision.close_ratio, depth_decision.valid_count);
  return diff_vln::fixed_backoff_waypoint(
      frame.current_state, config_.back_distance);
}

DiffVlnFsm::Located DiffVlnFsm::locate(const ParsedCommand& command, const FrameView& frame) {
  if (config_.output_mode == "2d") {
    return {vlm_.search_and_locate(
        frame.rgb_image, command.object_name, config_.grounding_mode), {}, {}};
  }
  Located result;
  try {
    const auto& base = config_.base;
    if (frame.rgb_image.cols() != base.color_width || frame.rgb_image.rows() != base.color_height)
      throw std::runtime_error("RGB size does not match configured camera dimensions");
    double offset = std::max(command.distance.value_or(0.6), config_.safe_distance);
    if (command.nav_mode == "side") {
      offset = std::max(command.distance.value_or(config_.side_distance), config_.side_distance);
    } else if (command.nav_mode == "above") {
      offset = std::max(command.distance.value_or(base.safe_dis_above), base.safe_dis_above) +
          base.body_bottom_offset;
    }
    const auto request = base_policy_.prepareIndexedWaypoint(frame, command, offset);
    result.marked = request.image;
    result.raw_response = vlm_.invoke_indexed(request.image, request.prompt, request.grammar);
    result.point = parse_indexed_waypoint(request, result.raw_response);
    result.visible = result.point.has_value();
    result.request_ok = true;
  } catch (const std::exception& error) {
    result.raw_response = error.what();
    ROS_WARN("[diff-vln-fsm] 3d grounding failed: %s", error.what());
  }
  return result;
}

void DiffVlnFsm::execGroundSearch(
    const diff_vln::ParsedCommand& command, const FrameView& frame, int generation,
    const std::string& target_label) {
  publishMissionImages(frame.rgb_image);
  ROS_INFO(
      "[diff-vln-fsm] ground perception test for target: %s",
      command.object_name.c_str());
  const auto observation = locate(command, frame);
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (generation != task_generation_ || commands_.empty()) return;
  }
  std::string result;
  if (!observation.request_ok) {
    if (config_.output_mode == "3d") return failCurrentTask(generation, kIndexedFailure);
    result = "[识别失败] 视觉模型请求失败，未执行任何飞行动作";
  } else if (observation.visible) {
    // Ground tests show the same annotations without dispatching a goal.
    if (observation.point) publishIndexedImage(observation.marked);
    if (observation.bbox.has_value()) {
      publishNavigationImage(frame.rgb_image, *observation.bbox);
    }
    result = "[识别结果] 当前画面识别到" + target_label +
        "；本次仅进行地面识别，未发送飞行动作";
  } else {
    result = "[识别结果] 当前画面未识别到" + target_label +
        "；本次仅进行地面识别，未发送飞行动作";
  }
  publishNavigationProgress(result);
  finishCurrentCommand(
      generation, "[已完成] 地面目标识别测试结束，可以输入下一条指令");
}

bool DiffVlnFsm::execWaitFreshFrameLocked(const FrameView& frame) {
  if (!(search_frame_after_ < frame.stamp)) return false;
  search_frame_after_ = ros::Time{};
  search_frame_wait_started_ = ros::WallTime{};
  changeFsmStateLocked({FsmState::Search});
  return true;
}

bool DiffVlnFsm::execConfirmTopLocked(const FrameView& frame) const {
  return top_frame_seen_ < frame.stamp && !frame.cloud_stamp.isZero() &&
      top_cloud_seen_ < frame.cloud_stamp;
}

void DiffVlnFsm::execSearch(
    const diff_vln::ParsedCommand& command,
    const FrameView& frame,
    int generation) {
  const std::string target_label = command.object_name.empty()
      ? std::string("指定目标")
      : std::string("“") + command.object_name + "”";
  FsmState phase;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (generation != task_generation_ || fsm_state_ == FsmState::WaitStop) return;
    switch (fsm_state_) {
      case FsmState::ConfirmTop:
        if (!execConfirmTopLocked(frame)) return;
        break;
      case FsmState::WaitFreshFrame:
        if (!execWaitFreshFrameLocked(frame)) return;
        break;
      default:
        break;
    }
    phase = fsm_state_;
  }
  if (phase == FsmState::GroundSearch) {
    return execGroundSearch(command, frame, generation, target_label);
  }
  const bool confirming_top = phase == FsmState::ConfirmTop;
  bool approaching;
  {
    std::lock_guard<std::mutex> guard(lock_);
    // A success arriving after the frame was claimed does not invalidate
    // the in-flight recognition of that same temporary approach.
    const auto current = logicalPhaseLocked().state;
    approaching = current == FsmState::Approach ||
        (current == FsmState::ActionSucceeded && action_->completion == CompletionMode::ReacquireSearch);
  }
  const auto backoff = (approaching || confirming_top) ? std::optional<diff_vln::Pose6>{} : backoffWaypoint(frame);
  if (backoff.has_value()) {
    if (publishAction(
        *backoff, false, {}, CompletionMode::ReplanCommand,
        generation)) {
      std::ostringstream progress;
      progress << std::fixed << std::setprecision(2)
               << "[避障] 搜索" << target_label
               << "前检测到近距离障碍物，先后退至导航点 (x="
               << backoff->at(0) << ", y=" << backoff->at(1)
               << ", z=" << backoff->at(2)
               << ")，随后继续识别";
      publishNavigationProgress(progress.str());
    }
    return;
  }
  publishMissionImages(frame.rgb_image);
  ROS_INFO(
      "[diff-vln-fsm] requesting VLN for target: %s",
      command.object_name.c_str());
  const auto observation = locate(command, frame);
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (generation != task_generation_ || commands_.empty()) return;
    if (approaching) {
      approach_next_recognition_ = ros::WallTime::now() +
          ros::WallDuration(observation.request_ok ? 0.0 : config_.reacquire_interval);
    }
  }
  const bool valid_bbox = observation.bbox &&
      std::all_of(observation.bbox->begin(), observation.bbox->end(),
                  [](double value) { return std::isfinite(value); }) &&
      observation.bbox->at(0) >= 0.0 && observation.bbox->at(1) >= 0.0 &&
      observation.bbox->at(2) > observation.bbox->at(0) &&
      observation.bbox->at(3) > observation.bbox->at(1) &&
      observation.bbox->at(2) <= frame.rgb_image.cols() &&
      observation.bbox->at(3) <= frame.rgb_image.rows();
  if (config_.output_mode == "3d" && !observation.request_ok)
    return failCurrentTask(generation, kIndexedFailure, true);
  const bool located = observation.request_ok && observation.visible &&
      (config_.output_mode == "3d" ? observation.point.has_value() : valid_bbox);
  if (approaching && !located) {
    publishNavigationProgress(observation.request_ok
        ? "[重识别] 当前未发现目标或识别框无效，保留原临时接近轨迹，继续识别"
        : "[重识别] 模型请求失败，保留原临时接近轨迹，稍后重试");
    return;
  }
  if (!observation.request_ok) {
    // The Python bridge caught endpoint failures as an empty observation;
    // search rotation/rise must continue instead of reporting false success.
    ROS_WARN(
        "[diff-vln-fsm] VLN request failed; treating as not visible: %s",
        observation.raw_response.c_str());
    publishNavigationProgress(
        "[搜索] 视觉模型请求失败，将按当前视角未找到目标处理并继续搜索");
  }
  ROS_INFO(
      "[diff-vln-fsm] visible=%s",
      observation.visible ? "true" : "false");
  if (confirming_top && !located) {
    observeTop(command,std::nullopt,frame,generation);
    return;
  }
  if (!located) {
    const auto latest = base_policy_.latestOdometry();
    if (!latest.has_value()) return;
    diff_vln::SearchPlan search;
    {
      std::lock_guard<std::mutex> guard(lock_);
      if (generation != task_generation_) return;
      search = diff_vln::plan_search_action(
          latest->pose, config_.stable, config_.stable_height,
          yaw_steps_taken_, config_.maximum_yaw_search,
          climb_steps_taken_, config_.maximum_z_search,
          config_.yaw_step_deg,
          search_left_degrees_, search_right_degrees_,
          config_.climb_step_m);
      yaw_steps_taken_ = search.yaw_steps_taken;
      climb_steps_taken_ = search.climb_steps_taken;
      search_left_degrees_ = search.search_left_deg;
      search_right_degrees_ = search.search_right_deg;
    }
    if (search.action == diff_vln::SearchAction::Exhausted) {
      ROS_WARN(
          "[diff-vln-fsm] target not found after two sweeps; task finished");
      publishNavigationProgress(
          "[搜索结束] 上升后再次环视仍未找到" + target_label +
          "，当前导航任务结束");
      finishCurrentCommand(generation);
    } else {
      const bool published = publishAction(
          search.waypoint, false, {}, CompletionMode::ReplanCommand,
          generation, false, std::nullopt,
          search.action == diff_vln::SearchAction::RotateYaw);
      if (published) {
        std::lock_guard<std::mutex> guard(lock_);
        if (generation == task_generation_) config_.stable_height = search.stable_height;
      }
      if (published &&
          search.action == diff_vln::SearchAction::RotateYaw) {
        const double yaw_delta_degrees =
            (search.waypoint[5] - latest->pose[5]) * 180.0 / M_PI;
        std::ostringstream progress;
        progress << std::fixed << std::setprecision(0)
                 << "[搜索] 当前视角未找到" << target_label << "，向"
                 << (yaw_delta_degrees >= 0.0 ? "左" : "右")
                 << "旋转 " << std::abs(yaw_delta_degrees)
                 << "°继续寻找";
        publishNavigationProgress(progress.str());
      } else if (
          published && search.action == diff_vln::SearchAction::Rise) {
        const double rise_distance = std::max(
            0.0, search.waypoint[2] - frame.current_state[2]);
        std::ostringstream progress;
        progress << std::fixed << std::setprecision(2)
                 << "[搜索] 第一圈未找到" << target_label
                 << "，主动上升 " << rise_distance
                 << " m 后继续环视搜索";
        publishNavigationProgress(progress.str());
      }
    }
    return;
  }
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (generation != task_generation_) return;
    // The Python text-command path reset these two counters immediately
    // after a visible observation, before 3-D projection.
    yaw_steps_taken_ = 0;
    climb_steps_taken_ = 0;
  }
  std::optional<DetectionNavigationPlan> plan;
  if (observation.point) {
    publishIndexedImage(observation.marked);
    const auto& hit = *observation.point;
    plan = base_policy_.indexedPlan(frame, hit, command);
    if (plan->top.valid && std::hypot(plan->top.position[0] - hit.surface[0],
                                     plan->top.position[1] - hit.surface[1]) > config_.top_association_distance) {
      plan->top.valid = false;
      plan->top.reason = "indexed_top_mismatch";
    }
  } else {
    publishNavigationImage(frame.rgb_image, *observation.bbox);
    plan = base_policy_.detectionPlan(
        frame, *observation.bbox, command.nav_mode, command.side,
        command.mission_type,
        command.distance.value_or(0.0), config_.safe_distance,
        true, config_.stable, config_.stable_height,
        config_.side_distance, config_.forward_distance);
    if (plan) publishPointCloudDebug(*plan);
  }
  if (!plan.has_value()) {
    ROS_WARN("[diff-vln-fsm] target visible but 3-D projection failed");
    publishPointCloudDebugFailure("projection_failed");
    if (confirming_top) { observeTop(command,std::nullopt,frame,generation); return; }
    if (approaching) {
      publishNavigationProgress("[重识别] 目标可见但尚无可靠位置，保留原临时接近轨迹，继续识别");
      return;
    }
    publishNavigationProgress(
        "[目标] 已初步识别" + target_label +
        "，但点云未确认有效深度，未发布导航点，当前任务结束");
    finishCurrentCommand(generation);
    return;
  }
  if (approaching) {
    if (!plan->depth_match_ok) {
      publishNavigationProgress("[重识别] 目标可见但深度尚未确认，保留原临时接近轨迹，继续识别");
      return;
    }
    {
      std::lock_guard<std::mutex> guard(lock_);
      if (generation != task_generation_) return;
      pending_detection_ = *plan;
      // Expected cancellation of this motion is part of the handover, not a
      // mission failure. The text command stays queued until formal arrival.
      action_.reset();
      pending_completion_.reset();
      changeFsmStateLocked({FsmState::Handover});
      requestStopLocked();
    }
    publishNavigationProgress("[目标确认] 已确认" + target_label + "的位置，准备先制动停稳，再前往目标附近");
    publishNavigationProgress("[制动中] 等待旧轨迹结束、规划器空闲和实际运动稳定");
    return;
  }
  if (plan->depth_match_ok) {
    if (command.nav_mode == "above") {
      if (!confirming_top) publishNavigationProgress("[目标] 已找到目标，正在确认上方导航位置");
      observeTop(command,plan,frame,generation);
      return;
    }
    dispatchConfirmedTarget(command, *plan, generation, TargetSource::Direct);
    return;
  }
  if (confirming_top) { observeTop(command,plan,frame,generation); return; }
  const auto latest = base_policy_.latestOdometry();
  if (!latest) return;
  auto target = plan->target_pose;
  if (!std::all_of(target.begin(), target.end(), [](double v) { return std::isfinite(v); })) {
    failCurrentTask(generation, "[任务失败] 临时目标包含无效坐标，未下发目标");
    return;
  }
  const double dz = target[2] - latest->pose[2];
  const double limit = config_.overdepth_loop_distance;
  if (!std::isfinite(dz) || std::abs(dz) > limit) {
    failCurrentTask(generation, "[任务失败] 临时目标高度超出接近距离限制，未下发目标");
    return;
  }
  const double dx = target[0] - latest->pose[0], dy = target[1] - latest->pose[1];
  const double horizontal = std::hypot(dx, dy);
  const double allowed = std::sqrt(std::max(0.0, limit * limit - dz * dz));
  if (horizontal > allowed && horizontal > 0.0) {
    target[0] = latest->pose[0] + dx * allowed / horizontal;
    target[1] = latest->pose[1] + dy * allowed / horizontal;
  }
  if (publishAction(target, true, plan->object_pose, CompletionMode::ReacquireSearch,
                    generation)) {
    std::lock_guard<std::mutex> guard(lock_);
    if (generation != task_generation_) return;
    approach_frame_stamp_ = frame.stamp;
    approach_next_recognition_ = ros::WallTime::now() + ros::WallDuration(config_.reacquire_interval);
    std::ostringstream message;
    message << std::fixed << std::setprecision(2)
            << "[接近] 目标深度尚未确认，发布临时接近点 (x=" << target[0]
            << ", y=" << target[1] << ", z=" << target[2] << ")，距离上限 "
            << limit << " m；沿原轨迹接近并持续重识别";
    publishNavigationProgress(message.str());
  }
}

bool DiffVlnFsm::navigationHeightAllowed(double height, int expected_generation) {
  int generation = -1;
  std::string rejection;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if ((expected_generation >= 0 && expected_generation != task_generation_) ||
        fsm_state_ == FsmState::WaitStop) return false;
    generation = task_generation_;
    if (!std::isfinite(height)) {
      rejection = "[高度限制] 导航目标高度无效，未下发目标，当前文本任务结束";
    } else if (config_.maximum_height_enabled && height >= config_.maximum_height) {
      std::ostringstream message;
      message << std::fixed << std::setprecision(3)
              << "[高度限制] 导航目标 z=" << height
              << " m 达到或超过天花板 z=" << config_.maximum_height
              << " m（世界坐标系），未下发目标，当前文本任务结束";
      rejection = message.str();
    } else if (config_.minimum_height_enabled && height < config_.minimum_height) {
      std::ostringstream message;
      message << std::fixed << std::setprecision(3)
              << "[高度限制] 导航目标 z=" << height
              << " m 低于最低允许高度 z=" << config_.minimum_height
              << " m（世界坐标系），未下发目标，当前文本任务结束";
      rejection = message.str();
    }
  }
  if (rejection.empty()) return true;
  failCurrentTask(generation, rejection, true);
  return false;
}

void DiffVlnFsm::beginTopConfirmation(int generation, const std::optional<FrameMeta>& after) {
  std::lock_guard<std::mutex> guard(lock_);
  if (generation != task_generation_ || fsm_state_ == FsmState::WaitStop) return;
  top_wait_started_ = ros::WallTime::now();
  top_frame_seen_ = after ? after->stamp : ros::Time{};
  top_cloud_seen_ = after ? after->cloud_stamp : ros::Time{};
  top_attempts_ = top_valid_frames_ = 0;
  top_anchor_.reset();
  changeFsmStateLocked({FsmState::ConfirmTop});
}

void DiffVlnFsm::observeTop(
    const diff_vln::ParsedCommand& command,
    const std::optional<diff_vln::ros1::DetectionNavigationPlan>& estimate,
    const FrameView& frame, int generation) {
  bool complete = false, exhausted = false, timed_out = false;
  auto plan = estimate.value_or(diff_vln::ros1::DetectionNavigationPlan{});
  std::string reason = estimate ? plan.top.reason : "observation_unavailable";
  int confirmations = 0;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (generation != task_generation_ || fsm_state_ == FsmState::WaitStop) return;
    if (top_wait_started_.isZero()) {
      top_wait_started_ = ros::WallTime::now();
      changeFsmStateLocked({FsmState::ConfirmTop});
    }
    timed_out = (ros::WallTime::now()-top_wait_started_).toSec() > config_.top_timeout;
    top_frame_seen_ = frame.stamp; top_cloud_seen_ = frame.cloud_stamp;
    ++top_attempts_;
    if (!timed_out && estimate && plan.depth_match_ok && plan.top.valid && !frame.cloud_stamp.isZero()) {
      const auto& p = plan.top.position;
      if (top_anchor_ && std::hypot(p[0]-top_anchor_->at(0),p[1]-top_anchor_->at(1)) > config_.top_association_distance) {
        reason = "target_association_unstable";
        top_valid_frames_ = 0;
      } else {
        if (!top_anchor_) { top_anchor_ = p; top_peak_ = p[2]; }
        top_peak_ = std::max(top_peak_,p[2]);
        if (top_valid_frames_ == 0 ||
            std::max(top_window_max_,p[2])-std::min(top_window_min_,p[2]) > config_.top_max_variation) {
          top_window_min_ = top_window_max_ = p[2]; top_valid_frames_ = 1;
        } else {
          top_window_min_ = std::min(top_window_min_,p[2]);
          top_window_max_ = std::max(top_window_max_,p[2]); ++top_valid_frames_;
        }
        if (top_valid_frames_ >= config_.top_confirmation_frames) {
          plan.top.position[2] = top_peak_;
          // Indexed XYZ is fixed by the chosen mark. The peak still sets the clearance floor.
          if (config_.output_mode == "2d") {
            plan.target_pose[0] = p[0]; plan.target_pose[1] = p[1];
            plan.target_pose[2] = top_peak_ +
                std::max(command.distance.value_or(config_.base.safe_dis_above), config_.base.safe_dis_above) +
                config_.base.body_bottom_offset;
          }
          complete = true;
          top_wait_started_ = ros::WallTime{};
        }
      }
    } else {
      top_valid_frames_ = 0;
      if (estimate && !plan.depth_match_ok) reason = "depth_unconfirmed";
    }
    confirmations = top_valid_frames_;
    exhausted = !complete && top_attempts_ >= config_.top_max_attempts;
  }
  if (point_cloud_debug_publisher_.getNumSubscribers() > 0) {
    std::ostringstream debug;
    debug << "[调试][顶部] reason=" << reason << ", confirmations=" << confirmations
          << "/" << config_.top_confirmation_frames << ", top_z=" << plan.top.position[2]
          << ", unique_points=" << plan.top.unique_points << ", target_points=" << plan.top.target_points
          << ", upper_points=" << plan.top.upper_points << ", support_points=" << plan.top.support_points
          << ", expanded_points=" << plan.top.expanded_points
          << ", plane=" << plan.top.plane_fitted << ", residual=" << plan.top.plane_residual
          << ", clearance=" << std::max(command.distance.value_or(config_.base.safe_dis_above),config_.base.safe_dis_above)
          << ", body_bottom_offset=" << config_.base.body_bottom_offset;
    std_msgs::String message; message.data = debug.str(); point_cloud_debug_publisher_.publish(message);
  }
  if (timed_out) failCurrentTask(generation,
      "[顶部估计失败] 等待有效的新观测超时，未下发上方目标");
  else if (complete) dispatchConfirmedTarget(command, plan, generation, TargetSource::ConfirmedTop);
  else if (exhausted) failCurrentTask(generation,
      "[顶部估计失败] 连续观测仍未确认目标顶部，未下发上方目标");
}

std::string DiffVlnFsm::aboveArrivalFailure(
    const diff_vln::Pose6& target, double minimum_z,
    const diff_vln::Pose6& actual) const {
  // Goal error uses the normal navigation radius. The safety floor is the
  // configured minimum clearance, not the user's (possibly larger) offset.
  if (!std::isfinite(minimum_z) || !std::isfinite(actual[2]) ||
      actual[2] + 1e-9 < minimum_z)
    return "实际到达高度未满足上方最小安全间距";
  if (spatialDistance(target, actual) > config_.search_success_distance + 1e-9)
    return "实际到达位置超出普通导航到点容差";
  return {};
}

void DiffVlnFsm::dispatchConfirmedTarget(
    const diff_vln::ParsedCommand& command,
    const diff_vln::ros1::DetectionNavigationPlan& plan, int generation, TargetSource source) {
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (generation != task_generation_) return;
    if (command.nav_mode == "above" && source != TargetSource::ConfirmedTop) return;
  }
  // Check even when the target is already within the arrival radius.
  if (!navigationHeightAllowed(plan.target_pose[2], generation)) return;
  const std::optional<double> minimum_above_z = command.nav_mode == "above"
      ? std::optional<double>(plan.top.position[2] + config_.base.safe_dis_above + config_.base.body_bottom_offset)
      : std::nullopt;
  if (minimum_above_z && (!plan.top.valid || !std::isfinite(*minimum_above_z) ||
                         plan.target_pose[2] + 1e-9 < *minimum_above_z)) {
    failCurrentTask(generation, "[任务失败] 上方目标无法满足最小安全间距，未下发目标");
    return;
  }
  const auto actual = base_policy_.latestOdometry();
  if (!actual) {
    failCurrentTask(generation, "[任务失败] 缺少新鲜里程计，未下发正式目标");
    return;
  }
  const double minimum_distance = command.nav_mode == "above"
      ? config_.base.safe_dis_above : config_.safe_distance;
  if ((command.nav_mode == "above" || command.nav_mode == "front") &&
      command.distance && *command.distance < minimum_distance) {
    std::ostringstream progress;
    progress << std::fixed << std::setprecision(2) << "[距离调整] 请求距离 " << *command.distance
             << " m 小于最小安全距离 " << minimum_distance << " m，按 " << minimum_distance << " m 执行";
    publishNavigationProgress(progress.str());
  }
  recordCommand(command, plan.target_pose, plan.object_pose, generation);
  const bool already_reached = minimum_above_z
      ? aboveArrivalFailure(plan.target_pose, *minimum_above_z, actual->pose).empty()
      : spatialDistance(plan.target_pose, actual->pose) < config_.search_success_distance;
  if (already_reached) {
    publishNavigationProgress("[目标] 已确认目标且当前已在目标附近，无需继续移动");
    finishCurrentCommand(generation, {}, actual);
    return;
  }
  const bool post_align = command.mission_type == 1 && !command.object_name.empty() &&
      (command.nav_mode.empty() || command.nav_mode == "basic") && command.side.empty();
  if (publishAction(plan.target_pose, true, plan.object_pose, CompletionMode::TargetTravel,
                    generation, post_align, std::nullopt, false, minimum_above_z)) {
    std::ostringstream message;
    if (command.nav_mode == "above") {
      message << std::fixed << std::setprecision(2) << "[导航] 目标高度 "
              << plan.target_pose[2] << " 米，已下发，等待执行";
      publishNavigationProgress(message.str());
      return;
    }
    message << std::fixed << std::setprecision(2) << "[导航] 已下发确认目标的导航点 (x="
            << plan.target_pose[0] << ", y=" << plan.target_pose[1]
            << ", z=" << plan.target_pose[2] << ")，等待执行";
    publishNavigationProgress(message.str());
  }
}

}  // namespace diff_vln::ros1
