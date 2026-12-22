#pragma once

#include <array>
#include <optional>
#include <string>
#include <vector>

namespace diff_exec {

using Vec2 = std::array<double, 2>;
using Vec3 = std::array<double, 3>;
using Pose6 = std::array<double, 6>;

struct PlanarAxes {
    Vec3 forward;
    Vec3 left;
    double yaw;
};

struct BackoffOptions {
    double back_distance;
    double clearance;
    std::optional<double> minimum_height;  // Inclusive when enabled.
    std::optional<double> maximum_height;  // Exclusive when enabled.
    std::optional<double> stable_height;
    double primary_weight;
    double secondary_weight;
};

struct BackoffSelection {
    Pose6 waypoint;
    double min_obstacle_distance_m;
    double mean_near_distance_m;
    double combined_score;
};

std::array<int, 4> sanitize_bbox_xyxy(
    const std::array<double, 4>& bbox,
    int width,
    int height);

std::array<double, 4> bbox_side_front_roi(
    const std::array<double, 4>& bbox,
    const std::string& side,
    double side_ratio,
    double front_ratio);

Vec2 body_xy_to_world_delta(double forward_m, double left_m, double yaw);

PlanarAxes planar_axes_from_bearing(
    const Vec3& origin,
    const Vec3& target,
    double fallback_yaw);

Vec3 robot_point_to_world(
    const Vec3& point,
    const Pose6& current_state,
    bool degrees,
    const std::string& point_order_in,
    const Vec3& point_axis_signs);

Pose6 finalize_waypoint_candidate(
    const Vec3& point_world,
    const Vec3& bearing_world,
    const Pose6& current_state,
    double pose_yaw,
    double half_width_m,
    double half_height_m,
    int mission_type,
    const std::string& direction,
    double d_side,
    double d_forward,
    bool is_stable,
    double stable_height);

Pose6 compose_detection_target(
    const Pose6& object_pose,
    const Pose6& default_target,
    const Vec3& forward_world,
    const Vec3& left_world,
    const std::string& nav_mode,
    const std::string& side,
    double requested_distance,
    double safe_distance,
    bool has_default_target,
    bool is_stable,
    double stable_height);

// near_3d is the subset of obstacles within clearance of current_state.
std::optional<BackoffSelection> select_directional_backoff(
    const Pose6& current_state,
    const std::vector<Vec3>& near_3d,
    const std::vector<Vec3>& obstacles,
    const BackoffOptions& options);

}  // namespace diff_exec
