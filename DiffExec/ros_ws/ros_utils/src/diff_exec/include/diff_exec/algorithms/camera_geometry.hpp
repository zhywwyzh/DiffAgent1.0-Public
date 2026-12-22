#pragma once

#include "diff_exec/algorithms/geometry.hpp"

#include <array>
#include <type_traits>
#include <vector>

namespace diff_exec {

using Mat3 = std::array<double, 9>;
using Quaternion4 = std::array<double, 4>;

struct AdjustedDepth {
    double value;
    bool safe_distance_enabled;
};

struct DepthBackoffDecision {
    bool required;
    int valid_count;
    double close_ratio;
};

struct CameraPose final {
    explicit CameraPose(const Pose6& pose) : value(pose) {}
    Pose6 value;
};

static_assert(!std::is_convertible_v<Pose6, CameraPose>);

Vec3 quaternion_to_euler(double x, double y, double z, double w);
Quaternion4 euler_to_quaternion(double roll, double pitch, double yaw);
Mat3 euler_rpy_to_matrix(double roll, double pitch, double yaw);

Vec3 backproject_pixel(
    double u,
    double v,
    double depth_value,
    double fx,
    double fy,
    double cx,
    double cy,
    bool range_mode);

std::array<int, 4> depth_bbox_inner_bounds(
    const std::array<double, 4>& bbox,
    int width,
    int height);

AdjustedDepth adjusted_depth_value(
    double depth_raw,
    double safe_distance,
    double depth_scale,
    bool safe_distance_enabled,
    bool pass_through);

Vec3 pixel_direction_world(
    double px,
    double py,
    double fx,
    double fy,
    double cx,
    double cy,
    const Mat3& rotation_world_camera);

Vec3 safe_distance_point(
    const Vec3& bearing_world,
    const Pose6& camera_state,
    double raw_depth,
    double safe_distance,
    bool apply_safe_distance,
    double depth_scale,
    bool pass_through,
    bool stable,
    double stable_height);

std::vector<Vec3> filter_near_points(
    const std::vector<Vec3>& points,
    const Vec3& current_xyz,
    double safe_distance);

DepthBackoffDecision depth_backoff_decision(
    const std::vector<double>& depth_values,
    double allow_min_depth,
    double back_percent);

DepthBackoffDecision cloud_depth_backoff_decision(
    const std::vector<Vec3>& cloud_world,
    const CameraPose& camera,
    double allow_min_depth,
    double back_percent);

}  // namespace diff_exec
