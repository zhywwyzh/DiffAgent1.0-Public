#include "diff_exec/algorithms/motion_waypoints.hpp"

#include <cmath>

namespace diff_exec {
namespace {

constexpr double kPi = 3.141592653589793238462643383279502884;

bool finite_pose(const Pose6& pose) {
    for (double value : pose) {
        if (!std::isfinite(value)) {
            return false;
        }
    }
    return true;
}

}  // namespace

double normalize_yaw(double yaw) {
    const double period = 2.0 * kPi;
    double normalized = std::fmod(yaw + kPi, period);
    if (normalized < 0.0) {
        normalized += period;
    }
    return normalized - kPi;
}

double angular_diff(double yaw_a, double yaw_b) {
    return normalize_yaw(yaw_a - yaw_b);
}

std::optional<double> compute_post_align_yaw(
    const Vec3& base_xyz,
    const Vec3& target_xyz,
    bool has_target,
    double target_yaw,
    bool target_has_yaw,
    double explicit_yaw,
    bool has_explicit_yaw) {
    if (has_explicit_yaw) {
        return normalize_yaw(explicit_yaw);
    }
    if (!has_target) {
        return std::nullopt;
    }
    const double dx = target_xyz[0] - base_xyz[0];
    const double dy = target_xyz[1] - base_xyz[1];
    if (std::hypot(dx, dy) < 1e-3) {
        if (target_has_yaw && std::isfinite(target_yaw)) {
            return normalize_yaw(target_yaw);
        }
        return std::nullopt;
    }
    return std::atan2(dy, dx);
}

std::optional<Pose6> post_align_waypoint(
    const Pose6& base_pose,
    double desired_yaw,
    double yaw_tolerance) {
    if (!finite_pose(base_pose) || !std::isfinite(desired_yaw)) {
        return std::nullopt;
    }
    if (std::abs(angular_diff(desired_yaw, base_pose[5])) < yaw_tolerance) {
        return std::nullopt;
    }
    return Pose6{
        base_pose[0], base_pose[1], base_pose[2], 0.0, 0.0,
        normalize_yaw(desired_yaw),
    };
}

std::optional<TranslationResult> translation_waypoint(
    const Pose6& current_state,
    const std::string& move_direction,
    double distance,
    double yaw_delta_degrees,
    const std::string& nav_mode,
    const std::string& side,
    int clock_hour,
    bool is_stable,
    double stable_height) {
    if (!finite_pose(current_state) || !std::isfinite(distance)) {
        return std::nullopt;
    }
    Pose6 waypoint = {
        current_state[0], current_state[1], current_state[2],
        0.0, 0.0, current_state[5],
    };
    double next_stable_height = stable_height;
    if (move_direction == "up" || move_direction == "down") {
        const double dz = (move_direction == "up" ? 1.0 : -1.0) * distance;
        waypoint[2] += dz;
        if (is_stable) {
            next_stable_height += dz;
        }
        return TranslationResult{waypoint, next_stable_height};
    }

    double body_forward = 0.0;
    double body_left = 0.0;
    if (move_direction == "forward") {
        body_forward = distance;
    } else if (move_direction == "back") {
        body_forward = -distance;
    } else if (move_direction == "left") {
        body_left = distance;
    } else if (move_direction == "right") {
        body_left = -distance;
    } else if (move_direction == "angled") {
        const double angle = yaw_delta_degrees * kPi / 180.0;
        body_forward = (nav_mode == "forward" ? 1.0 : -1.0) * distance * std::cos(angle);
        body_left = (side == "left" ? 1.0 : -1.0) * distance * std::sin(angle);
    } else if (move_direction == "clock") {
        int hour = clock_hour % 12;
        if (hour < 0) {
            hour += 12;
        }
        const double angle = static_cast<double>(hour) * 30.0 * kPi / 180.0;
        body_forward = distance * std::cos(angle);
        body_left = -distance * std::sin(angle);
    } else {
        return std::nullopt;
    }
    const Vec2 delta = body_xy_to_world_delta(body_forward, body_left, current_state[5]);
    waypoint[0] += delta[0];
    waypoint[1] += delta[1];
    return TranslationResult{waypoint, next_stable_height};
}

Pose6 fixed_backoff_waypoint(const Pose6& current_state, double back_distance) {
    return {
        current_state[0] - back_distance * std::cos(current_state[5]),
        current_state[1] - back_distance * std::sin(current_state[5]),
        current_state[2], 0.0, 0.0, current_state[5],
    };
}

}  // namespace diff_exec
