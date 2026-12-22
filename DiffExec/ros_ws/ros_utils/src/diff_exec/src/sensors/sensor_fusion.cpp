#include "diff_exec/sensors/sensor_fusion.hpp"

#include "diff_exec/algorithms/camera_geometry.hpp"
#include "diff_exec/algorithms/pixel_to_world.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <deque>
#include <limits>
#include <mutex>
#include <stdexcept>
#include <utility>

#include <cv_bridge/cv_bridge.h>
#include <geometry_msgs/PoseStamped.h>
#include <nav_msgs/Odometry.h>
#include <opencv2/imgcodecs.hpp>
#include <sensor_msgs/CompressedImage.h>
#include <sensor_msgs/Image.h>
#include <sensor_msgs/PointCloud2.h>
#include <sensor_msgs/point_cloud2_iterator.h>
#include <std_msgs/Bool.h>

namespace diff_exec::ros1 {
namespace {

struct Quaternion {
  double x = 0.0;
  double y = 0.0;
  double z = 0.0;
  double w = 1.0;
};

struct OdomSample {
  ros::Time stamp;
  diff_exec::Vec3 position{};
  Quaternion orientation;
};

struct RgbSample {
  ros::Time stamp;
  ImmutableImage image;
};

struct CloudOdomSample {
  OdomSample pose;
  std::string child_frame;
  ros::SteadyTime received;
};

struct PendingBodyCloud {
  sensor_msgs::PointCloud2ConstPtr message;
  ros::SteadyTime received;
};

constexpr std::size_t kCloudOdomLimit = 500;
constexpr std::size_t kPendingCloudLimit = 20;
constexpr std::size_t kBodyCloudPointLimit = 100000;
constexpr double kCloudWaitSeconds = 2.0;

bool finitePoint(const diff_exec::Vec3& point) {
  return std::isfinite(point[0]) && std::isfinite(point[1]) &&
      std::isfinite(point[2]);
}

Quaternion normalized(Quaternion value) {
  const double norm = std::sqrt(
      value.x * value.x + value.y * value.y +
      value.z * value.z + value.w * value.w);
  if (!std::isfinite(norm) || norm < 1e-12) return {};
  value.x /= norm;
  value.y /= norm;
  value.z /= norm;
  value.w /= norm;
  return value;
}

Quaternion slerp(Quaternion left, Quaternion right, double alpha) {
  left = normalized(left);
  right = normalized(right);
  double dot = left.x * right.x + left.y * right.y +
      left.z * right.z + left.w * right.w;
  if (dot < 0.0) {
    right.x = -right.x;
    right.y = -right.y;
    right.z = -right.z;
    right.w = -right.w;
    dot = -dot;
  }
  dot = std::max(-1.0, std::min(1.0, dot));
  if (dot > 0.9995) {
    return normalized({
        left.x + alpha * (right.x - left.x),
        left.y + alpha * (right.y - left.y),
        left.z + alpha * (right.z - left.z),
        left.w + alpha * (right.w - left.w),
    });
  }
  const double angle = std::acos(dot);
  const double sine = std::sin(angle);
  const double left_weight = std::sin((1.0 - alpha) * angle) / sine;
  const double right_weight = std::sin(alpha * angle) / sine;
  return normalized({
      left_weight * left.x + right_weight * right.x,
      left_weight * left.y + right_weight * right.y,
      left_weight * left.z + right_weight * right.z,
      left_weight * left.w + right_weight * right.w,
  });
}

diff_exec::Pose6 makePose(
    const diff_exec::Vec3& position,
    const Quaternion& orientation) {
  const auto euler = diff_exec::quaternion_to_euler(
      orientation.x, orientation.y, orientation.z, orientation.w);
  return {
      position[0], position[1], position[2],
      euler[0], euler[1], euler[2],
  };
}

}  // namespace

DepthBackoffDecision FrameView::depthBackoff(double allow_min_depth, double back_percent) const {
  return diff_exec::cloud_depth_backoff_decision(
      frame_.cloud_world, CameraPose{frame_.camera_state}, allow_min_depth, back_percent);
}

class SensorFusion::Impl final {
 public:
  Impl(ros::NodeHandle node, SensorFusionConfig config)
      : node_(std::move(node)), config_(std::move(config)) {
    if (!config_.cloud_odometry_topic.empty() &&
        (!std::isfinite(config_.cloud_odometry_cache_seconds) ||
         !std::isfinite(config_.cloud_odometry_max_gap) ||
         config_.cloud_odometry_max_gap <= 0.0 ||
         config_.cloud_odometry_cache_seconds < config_.cloud_odometry_max_gap ||
         config_.accumulator_frame_count < 1 || config_.accumulator_frame_count > 20)) {
      throw std::invalid_argument("invalid body-cloud cache/accumulation configuration");
    }
    odom_subscriber_ = node_.subscribe(
        config_.odom_topic, 200, &Impl::odomCallback, this,
        ros::TransportHints().tcpNoDelay());
    if (config_.rgb_topic.find("compressed") != std::string::npos) {
      compressed_rgb_subscriber_ = node_.subscribe(
          config_.rgb_topic, 10, &Impl::compressedRgbCallback, this,
          ros::TransportHints().tcpNoDelay());
    } else {
      rgb_subscriber_ = node_.subscribe(
          config_.rgb_topic, 10, &Impl::rgbCallback, this,
          ros::TransportHints().tcpNoDelay());
    }
    if (!config_.unity_depth_topic.empty()) {
      depth_subscriber_ = node_.subscribe(
          config_.unity_depth_topic, 4, &Impl::depthCallback, this,
          ros::TransportHints().tcpNoDelay());
      depth_request_ = node_.advertise<std_msgs::Bool>("/simulation/request_depth", 1);
      depth_timer_ = node_.createWallTimer(ros::WallDuration(0.5), &Impl::requestDepth, this);
    }
    const std::string cloud_input = config_.accumulator_enabled
        ? config_.cloud_topic_original : config_.cloud_topic;
    cloud_subscriber_ = node_.subscribe(
        cloud_input, 10, &Impl::cloudCallback, this,
        ros::TransportHints().tcpNoDelay());
    grid_subscriber_ = node_.subscribe(
        config_.grid_inflate_topic, 1, &Impl::gridCallback, this,
        ros::TransportHints().tcpNoDelay());
    if (config_.accumulator_enabled && !config_.cloud_topic.empty()) {
      accumulated_cloud_publisher_ =
          node_.advertise<sensor_msgs::PointCloud2>(config_.cloud_topic, 1);
    }
    state_publisher_ =
        node_.advertise<geometry_msgs::PoseStamped>("robot/current_state", 10);
    if (!config_.cloud_odometry_topic.empty()) {
      cloud_odometry_subscriber_ = node_.subscribe(
          config_.cloud_odometry_topic, 100, &Impl::cloudOdometryCallback, this,
          ros::TransportHints().tcpNoDelay());
      cloud_cleanup_timer_ = node_.createWallTimer(
          ros::WallDuration(0.2), &Impl::cloudCleanupCallback, this);
      ROS_INFO("[vln-native-base] cloud odometry=%s cache=%.1f s max_gap=%.3f s",
               config_.cloud_odometry_topic.c_str(),
               config_.cloud_odometry_cache_seconds, config_.cloud_odometry_max_gap);
    }
    ROS_INFO(
        "[vln-native-base] odom=%s rgb=%s cloud=%s accumulated_frames=%d",
        config_.odom_topic.c_str(), config_.rgb_topic.c_str(),
        cloud_input.c_str(),
        config_.accumulator_enabled ? config_.accumulator_frame_count : 1);
  }

  std::shared_ptr<const SynchronizedSensorFrame> pinFrame() const {
    std::lock_guard<std::mutex> guard(lock_);
    return frame_;
  }

  ros::Time frameStamp() const {
    std::lock_guard<std::mutex> guard(lock_);
    return frame_ ? frame_->stamp : ros::Time{};
  }

  std::optional<NativeCameraImage> latestCameraImage(double max_age) const {
    std::lock_guard<std::mutex> guard(lock_);
    if (!latest_rgb_ || latest_rgb_->image.empty() || !std::isfinite(max_age) || max_age <= 0.0)
      return std::nullopt;
    const double age = (ros::WallTime::now() - latest_rgb_received_).toSec();
    const double stamp_age = (ros::Time::now() - latest_rgb_->stamp).toSec();
    if (age < 0.0 || age > max_age || stamp_age < -0.05 || stamp_age > max_age)
      return std::nullopt;
    return NativeCameraImage{latest_rgb_->image.clone(), latest_rgb_->stamp};
  }

  std::optional<StampedOdometryPose> latestOdometry(double max_age) const {
    std::lock_guard<std::mutex> guard(lock_);
    if (!latest_odometry_.has_value() || max_age <= 0.0 ||
        !std::isfinite(max_age)) return std::nullopt;
    const double received_age =
        (ros::WallTime::now() - latest_odometry_received_).toSec();
    const double stamp_age =
        (ros::Time::now() - latest_odometry_->stamp).toSec();
    if (received_age < 0.0 || received_age > max_age ||
        stamp_age < -0.05 || stamp_age > max_age) return std::nullopt;
    return StampedOdometryPose{
        makePose(latest_odometry_->position, latest_odometry_->orientation),
        latest_odometry_->stamp};
  }

  std::vector<diff_exec::Vec3> inflatedObstacleSnapshot() const {
    std::lock_guard<std::mutex> guard(lock_);
    return inflated_obstacles_;
  }

  IndexedRequest prepareIndexedWaypoint(
      const SynchronizedSensorFrame& frame, const ParsedCommand& command, double offset) const {
    const bool dense = !config_.unity_depth_topic.empty();
    const cv::Mat depth = dense ? frame.depth_mm.value().clone() : cv::Mat{};
    return prepare_indexed_waypoint(
        frame.rgb_image.clone(), frame.fresh_cloud_world, frame.camera_state, colorCamera(),
        config_.point_cloud_max_range, command, offset, dense ? &depth : nullptr);
  }

  DetectionNavigationPlan indexedPlan(
      const SynchronizedSensorFrame& frame, const IndexedPoint& point, const ParsedCommand& command) const {
    DetectionNavigationPlan plan;
    plan.object_pose = plan.target_pose = frame.current_state;
    std::copy_n(point.surface.begin(), 3, plan.object_pose.begin());
    std::copy_n(point.waypoint.begin(), 3, plan.target_pose.begin());
    const auto& camera = frame.camera_state;
    plan.raw_depth = std::hypot(point.surface[0] - camera[0], point.surface[1] - camera[1],
                                point.surface[2] - camera[2]);
    plan.depth_match_ok = plan.raw_depth <= config_.point_cloud_max_range;
    if (command.nav_mode == "above") {
      if (!plan.depth_match_ok) {
        plan.target_pose[2] = frame.current_state[2];
        return plan;
      }
      // The cloud measures clearance independently of the selected waypoint.
      plan.top = estimate_object_top(
          frame.fresh_cloud_world, point.tile, frame.rgb_image.cols(), frame.rgb_image.rows(),
          colorCamera(), frame.camera_state, config_.point_cloud_max_range, config_.top_estimation);
    }
    return plan;
  }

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
      double forward_distance) const {
    static_cast<void>(safe_distance_enabled);
    if (frame.rgb_image.empty() || frame.cloud_world.empty()) {
      return std::nullopt;
    }
    try {
      diff_exec::pixel_to_world::Region region;
      region.kind = "bbox";
      region.bbox = bbox;
      region.has_bbox = true;
      region.u = static_cast<double>(
          (static_cast<long>(bbox[0]) + static_cast<long>(bbox[2])) / 2);
      region.v = static_cast<double>(
          (static_cast<long>(bbox[1]) + static_cast<long>(bbox[3])) / 2);
      const auto camera = colorCamera();
      diff_exec::pixel_to_world::Config conversion;
      conversion.source = "cloud_only";
      conversion.safe_distance = safe_distance;
      // The Python navigation path always uses if_safe_dis here.  Its
      // if_safe_mode parser field is a separate control flag and must not
      // disable the pixel-to-world safety offset.
      conversion.safe_enabled = true;
      conversion.mission_type = mission_type;
      conversion.stable = stable;
      conversion.stable_height = stable_height;
      conversion.max_overdepth = config_.maximum_overdepth;
      conversion.cloud_max_range = config_.point_cloud_max_range;
      conversion.ray_grid = config_.ray_grid;
      conversion.ray_max_distance = config_.ray_max_distance;
      conversion.ray_min_hits = config_.ray_min_hits;
      conversion.average_depth = true;
      conversion.percent_point = 0.3;
      const auto candidate =
          diff_exec::pixel_to_world::estimate_world_candidate(
              region, {}, frame.cloud_world,
              frame.rgb_image.rows(), frame.rgb_image.cols(),
              camera, camera, frame.camera_state, conversion);

      // Physical geometry must not inherit either flight stand-off or stable
      // flight altitude. The legacy helper still subtracts half safe_distance
      // even with apply_safe_distance=false, so it is not an object locator.
      const auto object_point = candidate.bearing_reference_point_world;
      const auto target_point = diff_exec::safe_distance_point(
          candidate.bearing_reference_point_world, frame.camera_state, candidate.raw_depth,
          safe_distance, true, 1.0, mission_type == 3,
          stable, stable_height);
      DetectionNavigationPlan result;
      result.object_pose = {
          object_point[0], object_point[1], object_point[2],
          frame.current_state[3], frame.current_state[4], frame.current_state[5]};
      result.target_pose = diff_exec::finalize_waypoint_candidate(
          target_point, candidate.bearing_reference_point_world, frame.current_state,
          frame.current_state[5], candidate.half_width_m, candidate.half_height_m,
          mission_type, "", side_distance, forward_distance,
          stable, stable_height);
      const auto axes = diff_exec::planar_axes_from_bearing(
          {frame.current_state[0], frame.current_state[1], frame.current_state[2]},
          object_point, frame.current_state[5]);
      if (navigation_mode == "side" && (side == "left" || side == "right")) {
        const auto default_target = diff_exec::finalize_waypoint_candidate(
            target_point, candidate.bearing_reference_point_world, frame.current_state,
            frame.current_state[5], candidate.half_width_m, candidate.half_height_m,
            mission_type, side, side_distance, forward_distance,
            stable, stable_height);
        result.target_pose = diff_exec::compose_detection_target(
            result.object_pose, default_target, axes.forward, axes.left,
            "side", side, requested_distance, safe_distance, true,
            stable, stable_height);
      } else if (navigation_mode == "above") {
        result.top = diff_exec::estimate_object_top(
            frame.fresh_cloud_world, bbox, frame.rgb_image.cols(), frame.rgb_image.rows(),
            camera, frame.camera_state, config_.point_cloud_max_range,
            config_.top_estimation);
        // An unconfirmed top never creates an ascent during temporary approach.
        result.target_pose[2] = frame.current_state[2];
        if (result.top.valid && candidate.match_ok) {
          result.target_pose[0] = result.top.position[0];
          result.target_pose[1] = result.top.position[1];
          result.target_pose[2] = result.top.position[2] +
              std::max(requested_distance, config_.safe_dis_above) + config_.body_bottom_offset;
        }
      } else if (navigation_mode == "front") {
        result.target_pose = diff_exec::compose_detection_target(
            result.object_pose, result.target_pose, axes.forward, axes.left,
            "front", side, requested_distance, safe_distance, true,
            stable, stable_height);
      }
      result.depth_match_ok = candidate.match_ok && candidate.selected_count >= 2 && !candidate.over_edge;
      result.over_edge = candidate.over_edge;
      result.raw_depth = candidate.raw_depth;
      result.overdepth_ratio = candidate.overdepth_ratio;
      result.patch_count = candidate.patch_count;
      result.valid_count = candidate.valid_count;
      result.ray_hit_count = candidate.ray_hit_count;
      result.selected_count = candidate.selected_count;
      result.fallback = candidate.fallback;
      return result;
    } catch (const std::exception& error) {
      ROS_WARN("[vln-native-base] bbox projection failed: %s", error.what());
      return std::nullopt;
    }
  }

 private:
  pixel_to_world::CameraIntrinsics colorCamera() const {
    return {config_.color_fx, config_.color_fy, config_.color_cx, config_.color_cy};
  }

  static std::vector<diff_exec::Vec3> decodeCloud(
      const sensor_msgs::PointCloud2& message,
      int stride,
      double z_offset) {
    std::vector<diff_exec::Vec3> output;
    if (message.width == 0 || message.height == 0) return output;
    output.reserve(
        static_cast<std::size_t>(message.width) * message.height /
        static_cast<std::size_t>(std::max(1, stride)) + 1);
    try {
      sensor_msgs::PointCloud2ConstIterator<float> x(message, "x");
      sensor_msgs::PointCloud2ConstIterator<float> y(message, "y");
      sensor_msgs::PointCloud2ConstIterator<float> z(message, "z");
      int finite_index = 0;
      for (; x != x.end(); ++x, ++y, ++z) {
        diff_exec::Vec3 point{
            static_cast<double>(*x), static_cast<double>(*y),
            static_cast<double>(*z) + z_offset};
        if (!finitePoint(point)) continue;
        // PointCloudAccumulator filters invalid points before applying
        // points[::stride].  Preserve that ordering exactly.
        if (finite_index++ % std::max(1, stride) == 0) {
          output.push_back(point);
        }
      }
    } catch (const std::exception& error) {
      ROS_WARN_THROTTLE(
          2.0, "[vln-native-base] point-cloud decode failed: %s", error.what());
      output.clear();
    }
    return output;
  }

  void odomCallback(const nav_msgs::OdometryConstPtr& message) {
    OdomSample sample;
    sample.stamp = message->header.stamp.isZero()
        ? ros::Time::now() : message->header.stamp;
    sample.position = {
        message->pose.pose.position.x,
        message->pose.pose.position.y,
        message->pose.pose.position.z};
    sample.orientation = {
        message->pose.pose.orientation.x,
        message->pose.pose.orientation.y,
        message->pose.pose.orientation.z,
        message->pose.pose.orientation.w};
    std::lock_guard<std::mutex> guard(lock_);
    const double quaternion_norm = std::sqrt(
        sample.orientation.x * sample.orientation.x +
        sample.orientation.y * sample.orientation.y +
        sample.orientation.z * sample.orientation.z +
        sample.orientation.w * sample.orientation.w);
    if (std::all_of(sample.position.begin(), sample.position.end(),
                    [](double value) { return std::isfinite(value); }) &&
        std::isfinite(quaternion_norm) && quaternion_norm > 1e-9 &&
        (!latest_odometry_.has_value() ||
         sample.stamp > latest_odometry_->stamp)) {
      latest_odometry_ = sample;
      latest_odometry_->orientation = normalized(sample.orientation);
      latest_odometry_received_ = ros::WallTime::now();
    }
    odometry_.push_back(sample);
    while (odometry_.size() > 1000) odometry_.pop_front();
  }

  std::optional<diff_exec::Pose6> interpolatedPose(
      const ros::Time& target) const {
    if (odometry_.empty()) return std::nullopt;
    if (odometry_.size() < 2) return std::nullopt;
    const double target_seconds = target.toSec();
    if (target_seconds < odometry_.front().stamp.toSec() - config_.odometry_slop ||
        target_seconds > odometry_.back().stamp.toSec() + config_.odometry_slop) {
      return std::nullopt;
    }
    auto upper = std::lower_bound(
        odometry_.begin(), odometry_.end(), target_seconds,
        [](const OdomSample& sample, double stamp) {
          return sample.stamp.toSec() < stamp;
        });
    if (upper == odometry_.begin()) {
      return makePose(upper->position, upper->orientation);
    }
    if (upper == odometry_.end()) {
      const auto& last = odometry_.back();
      return makePose(last.position, last.orientation);
    }
    const auto& right = *upper;
    const auto& left = *(upper - 1);
    const double interval = right.stamp.toSec() - left.stamp.toSec();
    if (interval <= 1e-9) return makePose(left.position, left.orientation);
    const double alpha = std::max(
        0.0, std::min(1.0,
        (target_seconds - left.stamp.toSec()) / interval));
    diff_exec::Vec3 position{};
    for (int axis = 0; axis < 3; ++axis) {
      position[axis] = left.position[axis] +
          alpha * (right.position[axis] - left.position[axis]);
    }
    return makePose(position, slerp(left.orientation, right.orientation, alpha));
  }

  bool tryBuildFrameLocked(bool warn_if_unavailable) {
    if (accumulated_cloud_.empty() || accumulated_cloud_stamp_.isZero()) {
      if (warn_if_unavailable) {
        ROS_WARN_THROTTLE(
            1.0, "[vln-native-base] point cloud contains no finite points");
      }
      return false;
    }
    if (!last_built_cloud_stamp_.isZero() &&
        accumulated_cloud_stamp_ == last_built_cloud_stamp_) {
      return false;
    }
    if (rgb_frames_.empty()) {
      if (warn_if_unavailable) {
        ROS_WARN_THROTTLE(
            1.0, "[vln-native-base] no RGB frame available for point cloud");
      }
      return false;
    }

    auto closest = rgb_frames_.end();
    std::optional<ImmutableImage> depth_mm;
    if (!config_.unity_depth_topic.empty()) {
      // The three callbacks can arrive in any order. Leave RGB queued until
      // both images and the current scan belong to the same Unity capture.
      for (const auto& [stamp, image] : depth_frames_) {
        if (stamp == accumulated_cloud_stamp_) {
          depth_mm = image;
          break;
        }
      }
      if (!depth_mm) return false;
      closest = std::find_if(rgb_frames_.begin(), rgb_frames_.end(), [&](const RgbSample& rgb) {
        return rgb.stamp == accumulated_cloud_stamp_ && rgb.image.cols() == depth_mm->cols() &&
            rgb.image.rows() == depth_mm->rows();
      });
      if (closest == rgb_frames_.end()) return false;
    } else {
      // With a 30 Hz camera and a 10 Hz cloud, the latest RGB can move past
      // an otherwise valid pair before the cloud callback gets the lock.
      closest = std::min_element(
          rgb_frames_.begin(), rgb_frames_.end(),
          [this](const RgbSample& left, const RgbSample& right) {
            return std::abs((left.stamp - accumulated_cloud_stamp_).toSec()) <
                std::abs((right.stamp - accumulated_cloud_stamp_).toSec());
          });
    }
    const double closest_delta =
        std::abs((closest->stamp - accumulated_cloud_stamp_).toSec());
    if (closest_delta > config_.synchronization_slop) {
      if (warn_if_unavailable) {
        ROS_WARN_THROTTLE(
            1.0,
            "[vln-native-base] no RGB frame aligned with point cloud "
            "(closest_delta=%.3f s, slop=%.3f s, rgb_queue=%zu)",
            closest_delta, config_.synchronization_slop, rgb_frames_.size());
      }
      return false;
    }

    const auto pose = interpolatedPose(closest->stamp);
    if (!pose.has_value()) {
      if (warn_if_unavailable) {
        ROS_WARN_THROTTLE(
            1.0,
            "[vln-native-base] no odometry aligned with synchronized RGB "
            "frame (rgb_cloud_delta=%.3f s)",
            closest_delta);
      }
      return false;
    }
    const ros::Time selected_stamp = closest->stamp;
    auto selected_image = std::move(closest->image);
    const std::size_t selected_index = static_cast<std::size_t>(
        closest - rgb_frames_.begin());
    rgb_frames_.erase(
        rgb_frames_.begin(), rgb_frames_.begin() + selected_index + 1);

    // Both clouds belong to this frame, independent of the mutable input caches.
    SynchronizedSensorFrame frame{
        std::move(selected_image), accumulated_cloud_, *pose, *pose,
        selected_stamp, fresh_cloud_, accumulated_cloud_stamp_, std::move(depth_mm)};
    frame_ = std::make_shared<const SynchronizedSensorFrame>(std::move(frame));
    last_built_cloud_stamp_ = accumulated_cloud_stamp_;

    geometry_msgs::PoseStamped state;
    state.header.stamp = selected_stamp;
    state.header.frame_id = "world";
    state.pose.position.x = pose->at(0);
    state.pose.position.y = pose->at(1);
    state.pose.position.z = pose->at(2);
    const auto quaternion = diff_exec::euler_to_quaternion(
        pose->at(3), pose->at(4), pose->at(5));
    state.pose.orientation.x = quaternion[0];
    state.pose.orientation.y = quaternion[1];
    state.pose.orientation.z = quaternion[2];
    state.pose.orientation.w = quaternion[3];
    state_publisher_.publish(state);
    return true;
  }

  void requestDepth(const ros::WallTimerEvent&) {
    std_msgs::Bool enable;
    enable.data = true;
    depth_request_.publish(enable);
  }

  void depthCallback(const sensor_msgs::ImageConstPtr& message) {
    if (message->encoding != "16UC1" || message->header.stamp.isZero() ||
        message->width != static_cast<unsigned>(config_.color_width) ||
        message->height != static_cast<unsigned>(config_.color_height) ||
        message->step != message->width * 2 ||
        message->data.size() != static_cast<std::size_t>(message->step) * message->height) {
      ROS_WARN("[vln-native-base] invalid Unity depth image");
      return;
    }
    try {
      auto depth = ImmutableImage::copyOf(cv_bridge::toCvShare(message, "16UC1")->image);
      std::lock_guard<std::mutex> guard(lock_);
      depth_frames_.emplace_back(message->header.stamp, std::move(depth));
      while (depth_frames_.size() > 6) depth_frames_.pop_front();
      tryBuildFrameLocked(false);
    } catch (const cv_bridge::Exception& error) {
      ROS_WARN("[vln-native-base] depth conversion failed: %s", error.what());
    }
  }

  void storeRgb(const cv::Mat& image, ros::Time stamp) {
    if (image.empty()) return;
    if (stamp.isZero() && config_.unity_depth_topic.empty()) stamp = ros::Time::now();
    RgbSample sample{stamp, ImmutableImage::copyOf(image)};
    std::lock_guard<std::mutex> guard(lock_);
    latest_rgb_ = sample;
    latest_rgb_received_ = ros::WallTime::now();
    rgb_frames_.push_back(std::move(sample));
    while (rgb_frames_.size() > 50) rgb_frames_.pop_front();
    // Retry silently for cloud-first delivery.  A diagnostic warning is more
    // meaningful when a new cloud arrives and no queued RGB can match it.
    tryBuildFrameLocked(false);
  }

  void rgbCallback(const sensor_msgs::ImageConstPtr& message) {
    try {
      storeRgb(
          cv_bridge::toCvCopy(message, "bgr8")->image,
          message->header.stamp);
    } catch (const cv_bridge::Exception& error) {
      ROS_WARN_THROTTLE(
          1.0, "[vln-native-base] RGB decode failed: %s", error.what());
    }
  }

  void compressedRgbCallback(
      const sensor_msgs::CompressedImageConstPtr& message) {
    try {
      const cv::Mat encoded(
          1, static_cast<int>(message->data.size()), CV_8UC1,
          const_cast<unsigned char*>(message->data.data()));
      storeRgb(cv::imdecode(encoded, cv::IMREAD_COLOR), message->header.stamp);
    } catch (const cv::Exception& error) {
      ROS_WARN_THROTTLE(
          1.0, "[vln-native-base] compressed RGB decode failed: %s",
          error.what());
    }
  }

  void cloudCallback(const sensor_msgs::PointCloud2ConstPtr& message) {
    if (!config_.cloud_odometry_topic.empty()) {
      if (message->header.stamp.isZero() || message->header.frame_id.empty() ||
          static_cast<std::size_t>(message->width) * message->height > kBodyCloudPointLimit ||
          message->data.size() > 8 * 1024 * 1024) {
        ROS_WARN_THROTTLE(1.0, "[vln-native-base] invalid/oversized body cloud; discarded");
        return;
      }
      std::lock_guard<std::mutex> guard(cloud_input_lock_);
      pruneCloudInputLocked();
      if (message->header.stamp <= last_body_cloud_stamp_) return;
      auto position = std::lower_bound(
          pending_body_clouds_.begin(), pending_body_clouds_.end(), message->header.stamp,
          [](const PendingBodyCloud& cloud, const ros::Time& stamp) {
            return cloud.message->header.stamp < stamp;
          });
      if (position != pending_body_clouds_.end() &&
          position->message->header.stamp == message->header.stamp) return;
      pending_body_clouds_.insert(position, {message, ros::SteadyTime::now()});
      if (pending_body_clouds_.size() > kPendingCloudLimit) {
        pending_body_clouds_.pop_front();
        ROS_WARN_THROTTLE(1.0, "[vln-native-base] body-cloud wait queue full; discarded oldest");
      }
      drainBodyCloudsLocked();
      return;
    }
    const auto points = decodeCloud(
        *message,
        config_.accumulator_enabled ? config_.accumulator_downsample_stride : 1,
        0.0);
    storeCloud(message->header, points);
  }

  void cloudOdometryCallback(const nav_msgs::OdometryConstPtr& message) {
    const auto& p = message->pose.pose.position;
    const auto& q = message->pose.pose.orientation;
    const double norm_squared = q.x*q.x + q.y*q.y + q.z*q.z + q.w*q.w;
    if (message->header.stamp.isZero() ||
        message->header.frame_id != config_.point_cloud_frame ||
        message->child_frame_id.empty() || !finitePoint({p.x, p.y, p.z}) ||
        !std::isfinite(norm_squared) || norm_squared < 1e-12) {
      ROS_WARN_THROTTLE(1.0, "[vln-native-base] invalid cloud odometry pose/frames; discarded");
      return;
    }
    CloudOdomSample sample{
        {message->header.stamp, {p.x, p.y, p.z}, normalized({q.x, q.y, q.z, q.w})},
        message->child_frame_id, ros::SteadyTime::now()};
    std::lock_guard<std::mutex> guard(cloud_input_lock_);
    auto position = std::lower_bound(
        cloud_odometry_.begin(), cloud_odometry_.end(), sample.pose.stamp,
        [](const CloudOdomSample& odom, const ros::Time& stamp) {
          return odom.pose.stamp < stamp;
        });
    if (position != cloud_odometry_.end() && position->pose.stamp == sample.pose.stamp) {
      *position = std::move(sample);
    } else {
      cloud_odometry_.insert(position, std::move(sample));
    }
    pruneCloudInputLocked();
    drainBodyCloudsLocked();
  }

  std::optional<OdomSample> cloudPoseLocked(const std_msgs::Header& header) const {
    const auto right = std::lower_bound(
        cloud_odometry_.begin(), cloud_odometry_.end(), header.stamp,
        [](const CloudOdomSample& odom, const ros::Time& stamp) {
          return odom.pose.stamp < stamp;
        });
    if (right == cloud_odometry_.end() || right->child_frame != header.frame_id) {
      return std::nullopt;
    }
    if (right->pose.stamp == header.stamp) return right->pose;
    if (right == cloud_odometry_.begin()) return std::nullopt;
    const auto& left = *(right - 1);
    const double interval = (right->pose.stamp - left.pose.stamp).toSec();
    if (left.child_frame != header.frame_id || interval <= 0.0 ||
        interval > config_.cloud_odometry_max_gap) return std::nullopt;
    const double alpha = (header.stamp - left.pose.stamp).toSec() / interval;
    OdomSample result{header.stamp, {}, slerp(left.pose.orientation, right->pose.orientation, alpha)};
    for (int axis = 0; axis < 3; ++axis) {
      result.position[axis] = left.pose.position[axis] +
          alpha * (right->pose.position[axis] - left.pose.position[axis]);
    }
    return result;
  }

  // cloud_input_lock_ serializes transformed frames and is always taken before
  // lock_. The original EKF/RGB synchronization path only takes lock_.
  void pruneCloudInputLocked() {
    const auto now = ros::SteadyTime::now();
    if (!cloud_odometry_.empty()) {
      const auto newest = cloud_odometry_.back().pose.stamp;
      cloud_odometry_.erase(std::remove_if(
          cloud_odometry_.begin(), cloud_odometry_.end(), [&](const CloudOdomSample& sample) {
            return (now - sample.received).toSec() > config_.cloud_odometry_cache_seconds ||
                (newest - sample.pose.stamp).toSec() > config_.cloud_odometry_cache_seconds;
          }), cloud_odometry_.end());
      while (cloud_odometry_.size() > kCloudOdomLimit) cloud_odometry_.pop_front();
    }
    pending_body_clouds_.erase(std::remove_if(
        pending_body_clouds_.begin(), pending_body_clouds_.end(), [&](const PendingBodyCloud& cloud) {
          if ((now - cloud.received).toSec() > kCloudWaitSeconds) {
            ROS_WARN_THROTTLE(1.0, "[vln-native-base] body cloud timed out waiting for matching odometry");
            return true;
          }
          return cloud.message->header.stamp <= last_body_cloud_stamp_;
        }), pending_body_clouds_.end());
    if (!last_body_cloud_received_.isZero() &&
        (now - last_body_cloud_received_).toSec() > kCloudWaitSeconds) {
      std::lock_guard<std::mutex> guard(lock_);
      cloud_frames_.clear();
      cloud_frame_stamps_.clear();
      std::vector<diff_exec::Vec3>().swap(accumulated_cloud_);
      accumulated_cloud_stamp_ = ros::Time{};
      frame_.reset();  // An in-flight inference owns its own snapshot.
      last_body_cloud_received_ = ros::SteadyTime{};
    }
  }

  void drainBodyCloudsLocked() {
    for (auto it = pending_body_clouds_.begin(); it != pending_body_clouds_.end();) {
      if (it->message->header.stamp <= last_body_cloud_stamp_) {
        it = pending_body_clouds_.erase(it);
        continue;
      }
      const auto pose = cloudPoseLocked(it->message->header);
      if (!pose) { ++it; continue; }  // A late old scan must not block newer matched scans.
      auto points = decodeCloud(*it->message,
          config_.accumulator_enabled ? config_.accumulator_downsample_stride : 1, 0.0);
      if (!points.empty()) {
        const auto euler = makePose(pose->position, pose->orientation);
        const auto rotation = diff_exec::euler_rpy_to_matrix(euler[3], euler[4], euler[5]);
        for (auto& point : points) {
          const auto source = point;
          for (int axis = 0; axis < 3; ++axis) {
            point[axis] = rotation[3*axis] * source[0] + rotation[3*axis+1] * source[1] +
                rotation[3*axis+2] * source[2] + pose->position[axis];
          }
        }
        auto header = it->message->header;
        header.frame_id = config_.point_cloud_frame;
        storeCloud(header, points);  // Existing z offset is applied only after the transform.
        last_body_cloud_stamp_ = header.stamp;
        last_body_cloud_received_ = it->received;
      }
      it = pending_body_clouds_.erase(it);
    }
  }

  void cloudCleanupCallback(const ros::WallTimerEvent&) {
    std::lock_guard<std::mutex> guard(cloud_input_lock_);
    pruneCloudInputLocked();
  }

  void storeCloud(const std_msgs::Header& header, const std::vector<diff_exec::Vec3>& points) {
    std::vector<diff_exec::Vec3> accumulated;
    {
      std::lock_guard<std::mutex> guard(lock_);
      if (config_.accumulator_enabled) {
        if (!config_.cloud_odometry_topic.empty()) {
          // A low-rate/recovering stream must not merge old scans indefinitely.
          while (!cloud_frame_stamps_.empty() &&
                 (header.stamp - cloud_frame_stamps_.front()).toSec() > kCloudWaitSeconds) {
            cloud_frames_.pop_front();
            cloud_frame_stamps_.pop_front();
          }
        }
        if (!points.empty()) {
          cloud_frames_.push_back(points);
          if (!config_.cloud_odometry_topic.empty()) cloud_frame_stamps_.push_back(header.stamp);
        }
        while (cloud_frames_.size() >
               static_cast<std::size_t>(std::max(1, config_.accumulator_frame_count))) {
          cloud_frames_.pop_front();
          if (!config_.cloud_odometry_topic.empty()) cloud_frame_stamps_.pop_front();
        }
        std::size_t count = 0;
        for (const auto& frame : cloud_frames_) count += frame.size();
        accumulated.reserve(count);
        for (const auto& frame : cloud_frames_) {
          accumulated.insert(accumulated.end(), frame.begin(), frame.end());
        }
      } else {
        accumulated = points;
      }
      accumulated_cloud_ = accumulated;
      fresh_cloud_ = points;
      if (std::abs(config_.point_cloud_z_offset) > 1e-12) {
        for (auto& point : accumulated_cloud_) {
          point[2] += config_.point_cloud_z_offset;
        }
        for (auto& point : fresh_cloud_) point[2] += config_.point_cloud_z_offset;
      }
      accumulated_cloud_stamp_ = header.stamp.isZero() && config_.unity_depth_topic.empty()
          ? ros::Time::now() : header.stamp;
      tryBuildFrameLocked(true);
    }
    if (config_.accumulator_enabled && accumulated_cloud_publisher_ &&
        !accumulated.empty()) {
      sensor_msgs::PointCloud2 output;
      output.header = header;
      output.header.frame_id = config_.point_cloud_frame;
      sensor_msgs::PointCloud2Modifier modifier(output);
      modifier.setPointCloud2FieldsByString(1, "xyz");
      modifier.resize(accumulated.size());
      sensor_msgs::PointCloud2Iterator<float> x(output, "x");
      sensor_msgs::PointCloud2Iterator<float> y(output, "y");
      sensor_msgs::PointCloud2Iterator<float> z(output, "z");
      for (const auto& point : accumulated) {
        *x = static_cast<float>(point[0]);
        *y = static_cast<float>(point[1]);
        *z = static_cast<float>(point[2]);
        ++x;
        ++y;
        ++z;
      }
      accumulated_cloud_publisher_.publish(output);
    }
  }

  void gridCallback(const sensor_msgs::PointCloud2ConstPtr& message) {
    const auto points = decodeCloud(*message, 1, 0.0);
    std::lock_guard<std::mutex> guard(lock_);
    inflated_obstacles_ = points;
  }

  ros::NodeHandle node_;
  SensorFusionConfig config_;
  ros::Subscriber odom_subscriber_;
  ros::Subscriber rgb_subscriber_;
  ros::Subscriber compressed_rgb_subscriber_;
  ros::Subscriber cloud_subscriber_;
  ros::Subscriber cloud_odometry_subscriber_;
  ros::WallTimer cloud_cleanup_timer_;
  ros::Subscriber grid_subscriber_;
  ros::Publisher accumulated_cloud_publisher_;
  ros::Publisher state_publisher_;
  mutable std::mutex lock_;
  std::mutex cloud_input_lock_;
  std::deque<CloudOdomSample> cloud_odometry_;
  std::deque<PendingBodyCloud> pending_body_clouds_;
  ros::Time last_body_cloud_stamp_;
  ros::SteadyTime last_body_cloud_received_;
  std::deque<OdomSample> odometry_;
  std::optional<OdomSample> latest_odometry_;
  ros::WallTime latest_odometry_received_;
  std::deque<RgbSample> rgb_frames_;
  std::optional<RgbSample> latest_rgb_;
  ros::WallTime latest_rgb_received_;
  std::deque<std::vector<diff_exec::Vec3>> cloud_frames_;
  std::deque<ros::Time> cloud_frame_stamps_;
  std::vector<diff_exec::Vec3> accumulated_cloud_;
  std::vector<diff_exec::Vec3> fresh_cloud_;
  ros::Time accumulated_cloud_stamp_;
  ros::Time last_built_cloud_stamp_;
  std::vector<diff_exec::Vec3> inflated_obstacles_;
  std::shared_ptr<const SynchronizedSensorFrame> frame_;
  std::deque<std::pair<ros::Time, ImmutableImage>> depth_frames_;
  ros::Subscriber depth_subscriber_;
  ros::Publisher depth_request_;
  ros::WallTimer depth_timer_;
};

SensorFusion::SensorFusion(
    ros::NodeHandle node,
    SensorFusionConfig config)
    : impl_(new Impl(std::move(node), std::move(config))) {}

SensorFusion::~SensorFusion() = default;

std::shared_ptr<const SynchronizedSensorFrame> SensorFusion::pinFrame() const {
  return impl_->pinFrame();
}

std::optional<SynchronizedSensorFrame> SensorFusion::frameSnapshot() const {
  const auto snapshot = pinFrame();
  if (!snapshot) return std::nullopt;
  return *snapshot;
}

ros::Time SensorFusion::frameStamp() const {
  return impl_->frameStamp();
}

std::optional<NativeCameraImage> SensorFusion::latestCameraImage(double max_age) const {
  return impl_->latestCameraImage(max_age);
}

std::optional<StampedOdometryPose> SensorFusion::latestOdometry(
    double max_age) const {
  return impl_->latestOdometry(max_age);
}

std::vector<diff_exec::Vec3>
SensorFusion::inflatedObstacleSnapshot() const {
  return impl_->inflatedObstacleSnapshot();
}

IndexedRequest SensorFusion::prepareIndexedWaypoint(
    const FrameView& frame, const ParsedCommand& command, double offset) const {
  return impl_->prepareIndexedWaypoint(frame.frame_, command, offset);
}

DetectionNavigationPlan SensorFusion::indexedPlan(
    const FrameView& frame, const IndexedPoint& point, const ParsedCommand& command) const {
  return impl_->indexedPlan(frame.frame_, point, command);
}

std::optional<DetectionNavigationPlan> SensorFusion::detectionPlan(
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
    double forward_distance) const {
  return detectionPlan(
      frame.frame_, bbox, navigation_mode, side, mission_type, requested_distance,
      safe_distance, safe_distance_enabled, stable, stable_height,
      side_distance, forward_distance);
}

std::optional<DetectionNavigationPlan> SensorFusion::detectionPlan(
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
    double forward_distance) const {
  return impl_->detectionPlan(
      frame, bbox, navigation_mode, side, mission_type, requested_distance,
      safe_distance, safe_distance_enabled, stable, stable_height,
      side_distance, forward_distance);
}

}  // namespace diff_exec::ros1
