#pragma once

#include "diff_exec/algorithms/geometry.hpp"
#include "diff_exec/types/immutable_image.hpp"
#include "diff_exec/algorithms/camera_geometry.hpp"
#include "diff_exec/algorithms/indexed_waypoint.hpp"
#include "diff_exec/algorithms/object_top_estimation.hpp"

#include <array>
#include <memory>
#include <optional>
#include <string>
#include <type_traits>
#include <utility>
#include <vector>

#include <opencv2/core/mat.hpp>
#include <ros/ros.h>

namespace diff_exec::ros1 {

struct SensorFusionConfig {
  std::string odom_topic = "/ekf/ekf_odom";
  std::string rgb_topic = "/camera/color/image_raw";
  std::string cloud_topic = "/vln_run/cloud_accumulated";
  std::string cloud_topic_original = "/laserMapping/cloud_registered";
  // Empty keeps the original world-cloud input path. Otherwise this odometry
  // maps the cloud's frame_id (child) into point_cloud_frame (parent).
  std::string cloud_odometry_topic;
  double cloud_odometry_cache_seconds = 5.0;
  double cloud_odometry_max_gap = 0.2;
  std::string grid_inflate_topic =
      "/drone_0_diff_planner_node/grid_map/occupancy_inflate";
  std::string point_cloud_frame = "world";
  double synchronization_slop = 0.1;
  double odometry_slop = 0.05;
  double point_cloud_z_offset = -0.1;
  double point_cloud_max_range = 10.0;
  double maximum_overdepth = 0.7;
  int accumulator_frame_count = 3;
  int accumulator_downsample_stride = 2;
  bool accumulator_enabled = true;
  int color_width = 640;
  int color_height = 480;
  double color_fx = 605.9127807617188;
  double color_fy = 604.3869018554688;
  double color_cx = 328.0902099609375;
  double color_cy = 249.55804443359375;
  int ray_grid = 3;
  double ray_max_distance = 0.2;
  int ray_min_hits = 2;
  double safe_dis_above = 0.8;
  double body_bottom_offset = 0.15;
  diff_exec::TopEstimationConfig top_estimation;
  // Only Unity RGB-D consumers request the extra render and exact synchronization.
  std::string unity_depth_topic;
};

struct SynchronizedSensorFrame {
  ImmutableImage rgb_image = ImmutableImage::copyOf(cv::Mat{});
  std::vector<diff_exec::Vec3> cloud_world;
  diff_exec::Pose6 current_state{};
  diff_exec::Pose6 camera_state{};
  ros::Time stamp;
  // One distinct scan, before accumulation, in the same world coordinates.
  std::vector<diff_exec::Vec3> fresh_cloud_world;
  ros::Time cloud_stamp;
  std::optional<ImmutableImage> depth_mm;
};

struct FrameMeta {
  Pose6 current_state{};
  ros::Time stamp;
  ros::Time cloud_stamp;
};

// Borrow a single synchronized frame. Use meta() to retain its pose and timestamps by value.
class FrameView final {
 public:
  FrameView(const FrameView&) = delete;
  FrameView& operator=(const FrameView&) = delete;
  FrameView(FrameView&&) = delete;
  FrameView& operator=(FrameView&&) = delete;

  const ImmutableImage& rgb_image;
  const Pose6& current_state;
  const ros::Time& stamp;
  const ros::Time& cloud_stamp;

  FrameMeta meta() const { return {current_state, stamp, cloud_stamp}; }
  DepthBackoffDecision depthBackoff(double allow_min_depth, double back_percent) const;

 private:
  friend class SensorFusion;
  explicit FrameView(const SynchronizedSensorFrame& frame)
      : rgb_image(frame.rgb_image), current_state(frame.current_state),
        stamp(frame.stamp), cloud_stamp(frame.cloud_stamp), frame_(frame) {}

  const SynchronizedSensorFrame& frame_;
};

static_assert(!std::is_copy_constructible_v<FrameView>);
static_assert(!std::is_move_constructible_v<FrameView>);

struct NativeCameraImage {
  cv::Mat image;
  ros::Time stamp;
};

struct StampedOdometryPose {
  diff_exec::Pose6 pose{};
  ros::Time stamp;
};

struct DetectionNavigationPlan {
  diff_exec::Pose6 object_pose{};
  diff_exec::Pose6 target_pose{};
  bool depth_match_ok = false;
  bool over_edge = false;
  double raw_depth = 0.0;
  double overdepth_ratio = 1.0;
  int patch_count = 0;
  int valid_count = 0;
  int ray_hit_count = 0;
  int selected_count = 0;
  std::string fallback = "none";
  diff_exec::TopEstimate top;
};

// Native replacement for base_policy_alpha.py. It owns the sensor callbacks,
// odometry alignment, point-cloud accumulation and bbox-to-world conversion.
class SensorFusion final {
 public:
  SensorFusion(
      ros::NodeHandle node,
      SensorFusionConfig config);
  ~SensorFusion();

  SensorFusion(const SensorFusion&) = delete;
  SensorFusion& operator=(const SensorFusion&) = delete;

  // The view and its references are valid only during this call. pinFrame()
  // releases the sensor mutex before inference or any other consumer runs.
  template<class Consumer>
  void withFrame(Consumer&& consume) const {
    const auto snapshot = pinFrame();
    if (!snapshot) {
      std::forward<Consumer>(consume)(static_cast<const FrameView*>(nullptr));
      return;
    }
    const FrameView view(*snapshot);
    std::forward<Consumer>(consume)(&view);
  }

  // Compatibility API for callers that need their own copies of the clouds.
  std::optional<SynchronizedSensorFrame> frameSnapshot() const;
  ros::Time frameStamp() const;
  // VQA reads a fresh camera image independently of cloud/odometry readiness.
  std::optional<NativeCameraImage> latestCameraImage(double max_age = 2.0) const;
  // Motion uses fresh odometry; image geometry keeps its synchronized pose.
  std::optional<StampedOdometryPose> latestOdometry(double max_age = 0.5) const;
  std::vector<diff_exec::Vec3> inflatedObstacleSnapshot() const;

  // Use the same pinned observation for candidate generation and top estimation.
  IndexedRequest prepareIndexedWaypoint(
      const FrameView& frame, const ParsedCommand& command, double offset) const;
  DetectionNavigationPlan indexedPlan(
      const FrameView& frame, const IndexedPoint& point, const ParsedCommand& command) const;

  std::optional<DetectionNavigationPlan> detectionPlan(
      const FrameView& frame,
      const std::array<double, 4>& bbox,
      const std::string& navigation_mode,
      const std::string& side,
      int mission_type,
      double requested_distance,
      double safe_distance,
      bool safe_distance_enabled,
      bool stable,
      double stable_height,
      double side_distance,
      double forward_distance) const;

  std::optional<DetectionNavigationPlan> detectionPlan(
      const SynchronizedSensorFrame& frame,
      const std::array<double, 4>& bbox,
      const std::string& navigation_mode,
      const std::string& side,
      int mission_type,
      double requested_distance,
      double safe_distance,
      bool safe_distance_enabled,
      bool stable,
      double stable_height,
      double side_distance,
      double forward_distance) const;

 private:
  std::shared_ptr<const SynchronizedSensorFrame> pinFrame() const;
  class Impl;
  std::unique_ptr<Impl> impl_;
};

}  // namespace diff_exec::ros1
