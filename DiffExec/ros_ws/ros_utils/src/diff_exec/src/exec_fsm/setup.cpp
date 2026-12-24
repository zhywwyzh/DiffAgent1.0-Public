#include "diff_exec/exec_fsm/state_machine.hpp"

#include "diff_exec/algorithms/object_top_estimation.hpp"

#include <cmath>
#include <cstdlib>
#include <initializer_list>
#include <stdexcept>
#include <utility>

#include <quadrotor_msgs/TakeoffLand.h>
#include <quadrotor_msgs/ExecResult.h>
#include <sensor_msgs/Image.h>
#include <std_msgs/Int32.h>
#include <yaml-cpp/yaml.h>

namespace diff_exec::ros1 {

namespace {

YAML::Node yamlNode(YAML::Node node, std::initializer_list<const char*> path) {
  for (const char* key : path) {
    if (!node || !node.IsMap()) return YAML::Node(YAML::NodeType::Undefined);
    const auto child = std::as_const(node)[key];
    if (!child) return child;
    // Rebind this handle only. Node assignment would change the shared tree.
    node.reset(child);
  }
  return node;
}

// Missing keys keep their defaults. Report malformed overrides to callers
// that require a valid value, such as an enabled navigation height limit.
template <typename Value>
bool yamlValue(const YAML::Node& node, Value& target) {
  if (!node) return true;
  try {
    target = node.as<Value>();
    return true;
  } catch (const YAML::Exception&) {
    return false;
  }
}

auto yamlSection(const YAML::Node& root, std::initializer_list<const char*> path) {
  return [section = yamlNode(root, path)](const char* key, auto& target) {
    return !section || !section.IsMap() || yamlValue(section[key], target);
  };
}

VlnFsmConfig loadVlnFsmConfig(const std::string& path) {
  if (path.empty()) throw std::runtime_error("~config_path is empty");
  const YAML::Node root = YAML::LoadFile(path);
  VlnFsmConfig config;
  yamlValue(yamlNode(root, {"variant"}), config.variant);

  const auto topics = yamlSection(root, {"ros", "topics"});
  if (config.variant == "unity") {
    topics("depth_topic", config.base.unity_depth_topic);
    if (config.base.unity_depth_topic.empty()) config.base.unity_depth_topic = "/simulation/depth";
  }
  topics("odom_topic", config.base.odom_topic);
  topics("rgb_topic", config.base.rgb_topic);
  topics("cloud_topic", config.base.cloud_topic);
  topics("cloud_topic_ori", config.base.cloud_topic_original);
  topics("cloud_odom_topic", config.base.cloud_odometry_topic);
  topics("grid_inflate_topic", config.base.grid_inflate_topic);
  topics("vln_request_topic", config.request_topic);
  topics("vln_result_topic", config.result_topic);

  const auto sync = yamlSection(root, {"ros", "sync"});
  sync("sync_slop", config.base.synchronization_slop);
  sync("odom_sync_slop", config.base.odometry_slop);

  const auto camera = yamlSection(root, {"ros", "camera"});
  camera("color_camera_width", config.base.color_width);
  camera("color_camera_height", config.base.color_height);
  camera("color_camera_fx", config.base.color_fx);
  camera("color_camera_fy", config.base.color_fy);
  camera("color_camera_cx", config.base.color_cx);
  camera("color_camera_cy", config.base.color_cy);

  const auto pointcloud = yamlSection(root, {"ros", "pointcloud", "common"});
  pointcloud("pc_frame_id", config.base.point_cloud_frame);
  pointcloud("pc_max_range", config.base.point_cloud_max_range);
  pointcloud("pc_z_offset", config.base.point_cloud_z_offset);
  pointcloud("max_overdepth", config.base.maximum_overdepth);
  pointcloud("ray_grid", config.base.ray_grid);
  pointcloud("ray_max_dist", config.base.ray_max_distance);
  pointcloud("ray_min_hits", config.base.ray_min_hits);

  const auto cloud = yamlSection(root, {"ros", "pointcloud", "cloud"});
  cloud("cloud_accumulator_enabled", config.base.accumulator_enabled);
  cloud("cloud_accumulator_frame_count", config.base.accumulator_frame_count);
  cloud("cloud_accumulator_downsample_stride", config.base.accumulator_downsample_stride);
  cloud("cloud_odom_cache_seconds", config.base.cloud_odometry_cache_seconds);
  cloud("cloud_odom_max_gap", config.base.cloud_odometry_max_gap);

  if (!yamlValue(yamlNode(root, {"policy", "vlm", "output_mode"}), config.output_mode) ||
      (config.output_mode != "2d" && config.output_mode != "3d"))
    throw std::invalid_argument("policy.vlm.output_mode must be 2d or 3d");
  yamlValue(yamlNode(root, {"policy", "vlm", "grounding_mode"}), config.grounding_mode);
  if (config.grounding_mode != "two_stage" && config.grounding_mode != "bbox_or_false")
    throw std::invalid_argument("invalid vlm.grounding_mode");

  yamlValue(yamlNode(root, {"policy", "text_planner", "timeout"}), config.text_planning_timeout);
  if (!std::isfinite(config.text_planning_timeout) || config.text_planning_timeout <= 0 ||
      config.text_planning_timeout > 300)
    throw std::invalid_argument("invalid text_planner.timeout (0,300]");

  const auto mission = yamlSection(root, {"policy", "mission"});
  mission("inference_timeout", config.inference_timeout);
  mission("min_action_wait", config.minimum_action_wait);
  mission("model_warmup_enabled", config.model_warmup_enabled);
  mission("model_warmup_timeout", config.model_warmup_timeout);

  const auto motion = yamlSection(root, {"policy", "motion"});
  motion("d_side", config.side_distance);
  motion("d_forward", config.forward_distance);
  motion("is_stable", config.stable);

  const auto safety = yamlSection(root, {"policy", "safety"});
  safety("safe_dis", config.safe_distance);
  if (!safety("min_height_enabled", config.minimum_height_enabled) ||
      !safety("max_height_enabled", config.maximum_height_enabled))
    throw std::invalid_argument("invalid navigation min_height_enabled/max_height_enabled");
  const bool min_read = safety("min_height", config.minimum_height);
  const bool max_read = safety("max_height", config.maximum_height);
  if (config.minimum_height_enabled && (!min_read || !std::isfinite(config.minimum_height)))
    throw std::invalid_argument("invalid navigation min_height");
  if (config.maximum_height_enabled &&
      (!max_read || !std::isfinite(config.maximum_height) || config.maximum_height <= 0.0))
    throw std::invalid_argument("invalid navigation max_height");
  if (config.minimum_height_enabled && config.maximum_height_enabled &&
      config.minimum_height >= config.maximum_height)
    throw std::invalid_argument("navigation min_height must be less than max_height");
  safety("safe_dis_above", config.base.safe_dis_above);
  safety("body_bottom_offset", config.base.body_bottom_offset);
  safety("search_success_distance_thresh", config.search_success_distance);
  safety("back_percent", config.back_percent);
  safety("allow_min_depth", config.allow_min_depth);
  safety("stable_height", config.stable_height);
  safety("back_dis", config.back_distance);
  safety("inflate_safe_dis", config.inflate_safe_distance);
  safety("backoff_primary_score_weight", config.backoff_primary_weight);
  safety("backoff_secondary_score_weight", config.backoff_secondary_weight);

  const auto top_estimation = yamlSection(root, {"policy", "top_estimation"});
  auto& top = config.base.top_estimation;
  top_estimation("voxel_size", top.voxel_size);
  top_estimation("cluster_radius", top.cluster_radius);
  top_estimation("depth_band", top.depth_band);
  top_estimation("support_radius", top.support_radius);
  top_estimation("upper_fraction", top.upper_fraction);
  top_estimation("bbox_expand_ratio", top.bbox_expand_ratio);
  top_estimation("bbox_expand_max_m", top.bbox_expand_max_m);
  top_estimation("min_points", top.min_points);
  top_estimation("min_top_points", top.min_top_points);
  top_estimation("confirmation_frames", config.top_confirmation_frames);
  top_estimation("max_attempts", config.top_max_attempts);
  top_estimation("timeout", config.top_timeout);
  top_estimation("max_variation", config.top_max_variation);
  top_estimation("association_distance", config.top_association_distance);
  if (!std::isfinite(config.base.safe_dis_above) || config.base.safe_dis_above <= 0 ||
      !std::isfinite(config.base.body_bottom_offset) || config.base.body_bottom_offset < 0 ||
      !diff_exec::valid_top_estimation_config(top) ||
      config.top_confirmation_frames < 2 || config.top_confirmation_frames > 10 ||
      config.top_max_attempts < config.top_confirmation_frames || config.top_max_attempts > 30 ||
      !std::isfinite(config.top_timeout) || config.top_timeout <= 0 ||
      !std::isfinite(config.top_max_variation) || config.top_max_variation <= 0 ||
      !std::isfinite(config.top_association_distance) || config.top_association_distance <= 0)
    throw std::invalid_argument("invalid above clearance/body offset/top estimation configuration");
  if (!std::isfinite(config.search_success_distance) || config.search_success_distance <= 0)
    throw std::invalid_argument("invalid search_success_distance_thresh");

  const auto search = yamlSection(root, {"policy", "search"});
  search("max_yaw_search", config.maximum_yaw_search);
  search("search_rot_yaw", config.yaw_step_deg);
  search("max_z_search", config.maximum_z_search);
  search("search_pos_z", config.climb_step_m);

  const auto overdepth = yamlSection(root, {"policy", "overdepth"});
  overdepth("reacquire_interval", config.reacquire_interval);
  overdepth("overdepth_loop_distance", config.overdepth_loop_distance);
  if (!std::isfinite(config.overdepth_loop_distance) || config.overdepth_loop_distance <= 0.0 ||
      !std::isfinite(config.reacquire_interval) || config.reacquire_interval <= 0.0)
    throw std::invalid_argument("invalid temporary approach distance/reacquire interval");

  const auto flight = yamlSection(root, {"policy", "flight_control"});
  flight("state_timeout", config.control_state_timeout);
  flight("ready_hold", config.control_ready_hold);
  flight("takeoff_state_checks_enabled", config.takeoff_state_checks_enabled);
  flight("takeoff_command_quiet", config.takeoff_command_quiet);
  flight("takeoff_accept_timeout", config.takeoff_accept_timeout);
  flight("takeoff_complete_timeout", config.takeoff_complete_timeout);
  flight("land_hover_timeout", config.land_hover_timeout);
  flight("land_accept_timeout", config.land_accept_timeout);
  flight("land_complete_timeout", config.land_complete_timeout);
  return config;
}

}  // namespace

DiffExecFsm::DiffExecFsm(ros::NodeHandle node, ros::NodeHandle private_node)
    : node_(std::move(node)),
      config_(loadConfig(private_node)),
      base_policy_(node_, config_.base),
      vlm_(config_.model_url, config_.inference_timeout) {
  const char* event_topic = std::getenv("COPAW_EXEC_TASK_EVENT_TOPIC");
  if (event_topic && !*event_topic) {
    throw std::invalid_argument("COPAW_EXEC_TASK_EVENT_TOPIC must not be empty");
  }
  request_subscriber_ = node_.subscribe(
      config_.request_topic, 10, &DiffExecFsm::requestCallback, this);
  chat_subscriber_ = node_.subscribe(
      "/exec/chat/request", 10, &DiffExecFsm::chatRequestCallback, this);
  chat_response_publisher_ = node_.advertise<std_msgs::String>("/exec/chat/response", 100);
  chat_timer_ = node_.createTimer(
      ros::Duration(0.05), &DiffExecFsm::chatWorkerCallback, this);
  completion_subscriber_ = node_.subscribe(
      "/exec/adapter/status", 20,
      &DiffExecFsm::motionStatusCallback, this);
  px4_state_subscriber_ = node_.subscribe(
      "/px4ctrl/state", 20, &DiffExecFsm::px4StateCallback, this);
  mavros_state_subscriber_ = node_.subscribe(
      "/mavros/state", 20, &DiffExecFsm::mavrosStateCallback, this);
  mavros_extended_state_subscriber_ = node_.subscribe(
      "/mavros/extended_state", 20,
      &DiffExecFsm::mavrosExtendedStateCallback, this);
  rc_subscriber_ = node_.subscribe(
      "/mavros/rc/in", 20, &DiffExecFsm::rcCallback, this);
  soft_stop_state_subscriber_ = node_.subscribe(
      "/exec/adapter/soft_stop_active", 10,
      &DiffExecFsm::softStopStateCallback, this);
  result_publisher_ =
      node_.advertise<quadrotor_msgs::ExecResult>(config_.result_topic, 10);
  motion_publisher_ =
      node_.advertise<MotionCommand>("/exec/adapter/command", 20);
  takeoff_land_publisher_ =
      node_.advertise<quadrotor_msgs::TakeoffLand>("/px4ctrl/takeoff_land", 10);
  first_image_publisher_ =
      node_.advertise<sensor_msgs::Image>("first_mission_image", 2);
  current_image_publisher_ =
      node_.advertise<sensor_msgs::Image>("current_mission_image", 2);
  navigation_image_publisher_ =
      node_.advertise<sensor_msgs::Image>("nav_mission_image", 2);
  command_type_publisher_ =
      node_.advertise<std_msgs::Int32>("monitor/command_type", 10);
  exec_state_publisher_ =
      node_.advertise<std_msgs::Int32>("monitor/exec_state", 10);
  command_status_publisher_ =
      node_.advertise<std_msgs::Int32>("monitor/command_status", 10);
  command_content_publisher_ =
      node_.advertise<std_msgs::String>("monitor/command_content", 10);
  navigation_progress_publisher_ =
      node_.advertise<std_msgs::String>("monitor/navigation_progress", 10);
  point_cloud_debug_publisher_ =
      node_.advertise<std_msgs::String>("monitor/exec_debug", 10);
  task_outcome_publisher_ =
      node_.advertise<std_msgs::String>("monitor/task_outcome", 10);
  task_event_publisher_ = node_.advertise<std_msgs::String>(
      event_topic ? event_topic : "/monitor/task_event", 50);
  finish_mission_publisher_ =
      node_.advertise<std_msgs::Bool>("monitor/finish_mission", 10);
  finish_command_publisher_ =
      node_.advertise<std_msgs::Bool>("monitor/finish_command", 10);
  action_in_progress_publisher_ =
      node_.advertise<std_msgs::Bool>("monitor/action_in_progress", 10);
  if_plan_publisher_ =
      node_.advertise<std_msgs::Bool>("monitor/if_plan", 10);
  monitor_timer_ = node_.createTimer(
      ros::Duration(0.1), &DiffExecFsm::monitorCallback, this);
  worker_timer_ = node_.createTimer(
      ros::Duration(0.05), &DiffExecFsm::workerCallback, this);
  readiness_timer_ = node_.createTimer(
      ros::Duration(0.1), &DiffExecFsm::readinessCallback, this);
  ROS_INFO(
      "[diff-exec-fsm] ready: request=%s result=%s model=%s grounding_mode=%s output_mode=%s",
      config_.request_topic.c_str(), config_.result_topic.c_str(),
      config_.model_url.c_str(), config_.grounding_mode.c_str(), config_.output_mode.c_str());
  if (!config_.takeoff_state_checks_enabled) {
    ROS_WARN(
        "[diff-exec-fsm] takeoff state checks are disabled; "
        "the downstream flight stack must validate takeoff safety");
  }
  ROS_INFO("Waiting for sensor readiness...");
}

VlnFsmConfig DiffExecFsm::loadConfig(ros::NodeHandle& private_node) {
  std::string path;
  private_node.param<std::string>("config_path", path, "");
  VlnFsmConfig config = loadVlnFsmConfig(path);
  if ((private_node.hasParam("output_mode") && !private_node.getParam("output_mode", config.output_mode)) ||
      (config.output_mode != "2d" && config.output_mode != "3d"))
    throw std::invalid_argument("output_mode must be 2d or 3d");
  if (config.output_mode == "2d") config.base.unity_depth_topic.clear();
  private_node.param<std::string>("model_url", config.model_url, config.model_url);
  private_node.param<std::string>("grounding_mode", config.grounding_mode, config.grounding_mode);
  if (config.grounding_mode != "two_stage" && config.grounding_mode != "bbox_or_false")
    throw std::invalid_argument("grounding_mode must be two_stage or bbox_or_false");
  private_node.param("motion_feedback_timeout", config.motion_feedback_timeout, 70.0);
  if (!std::isfinite(config.motion_feedback_timeout) || config.motion_feedback_timeout <= 0.0)
    throw std::invalid_argument("invalid motion_feedback_timeout");
  return config;
}

void DiffExecFsm::readinessCallback(const ros::TimerEvent&) {
  if (sensors_ready_.load(std::memory_order_acquire)) return;
  base_policy_.withFrame([this](const FrameView* frame) {
    if (frame) execInit(*frame);
  });
}

void DiffExecFsm::execInit(const FrameView& frame) {
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (sensors_ready_.load(std::memory_order_relaxed) ||
        model_warmup_started_) return;
    model_warmup_started_ = true;
  }
  readiness_timer_.stop();
  // Preserve the initialization stop/hold as soon as synchronized sensors
  // are available; model warmup must not delay this safety action.
  requestStop();

  if (config_.model_warmup_enabled) {
    const ros::WallTime started = ros::WallTime::now();
    ROS_INFO(
        "[diff-exec-fsm] warming up vision model with the first camera frame");
    const auto observation = vlm_.warmup(
        frame.rgb_image, "warmup calibration target",
        config_.model_warmup_timeout);
    const double elapsed = (ros::WallTime::now() - started).toSec();
    if (observation.request_ok) {
      ROS_INFO(
          "[diff-exec-fsm] vision model warmup completed in %.2f s",
          elapsed);
    } else {
      ROS_WARN(
          "[diff-exec-fsm] vision model warmup failed after %.2f s; "
          "startup will continue",
          elapsed);
    }
  }

  {
    std::lock_guard<std::mutex> guard(lock_);
    // Text admission may already have advanced while warmup ran.
    auto next = logicalPhaseLocked();
    if (next.state == FsmState::Init) next.state = FsmState::Idle;
    changeFsmStateLocked(next, StopUpdate::Keep,
                         commands_.empty() ? MonitorUpdate::WaitMission : MonitorUpdate::Plan);
    sensors_ready_.store(true, std::memory_order_release);
  }
  ROS_INFO(
      "[diff-exec-fsm] ========== Diff-Exec started successfully "
      "(Initialization complete) ==========");
}

}  // namespace diff_exec::ros1
