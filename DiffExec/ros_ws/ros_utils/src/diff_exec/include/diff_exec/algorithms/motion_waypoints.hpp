#pragma once

#include "diff_exec/algorithms/geometry.hpp"

#include <optional>
#include <string>

namespace diff_exec {

struct TranslationResult {
    Pose6 waypoint;
    double stable_height;
};

double normalize_yaw(double yaw);
double angular_diff(double yaw_a, double yaw_b);

std::optional<double> compute_post_align_yaw(
    const Vec3& base_xyz,
    const Vec3& target_xyz,
    bool has_target,
    double target_yaw,
    bool target_has_yaw,
    double explicit_yaw,
    bool has_explicit_yaw);

std::optional<Pose6> post_align_waypoint(
    const Pose6& base_pose,
    double desired_yaw,
    double yaw_tolerance);

std::optional<TranslationResult> translation_waypoint(
    const Pose6& current_state,
    const std::string& move_direction,
    double distance,
    double yaw_delta_degrees,
    const std::string& nav_mode,
    const std::string& side,
    int clock_hour,
    bool is_stable,
    double stable_height);

Pose6 fixed_backoff_waypoint(const Pose6& current_state, double back_distance);

}  // namespace diff_exec
