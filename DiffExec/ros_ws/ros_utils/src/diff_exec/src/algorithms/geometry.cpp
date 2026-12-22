#include "diff_exec/algorithms/geometry.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace diff_exec {
namespace {

constexpr double kPi = 3.141592653589793238462643383279502884;
constexpr double kNormEpsilon = 1e-12;

double clamp(double value, double lower, double upper) {
    return std::max(lower, std::min(upper, value));
}

Vec3 normalize_planar(const Vec3& value) {
    const double norm = std::hypot(value[0], value[1]);
    return {
        value[0] / (norm + kNormEpsilon),
        value[1] / (norm + kNormEpsilon),
        0.0,
    };
}

PlanarAxes planar_axes_from_yaw(double yaw) {
    Vec3 forward = normalize_planar({std::cos(yaw), std::sin(yaw), 0.0});
    Vec3 left = normalize_planar({-forward[1], forward[0], 0.0});
    return {forward, left, yaw};
}

Vec3 add_scaled(const Vec3& base, const Vec3& delta, double scale) {
    return {
        base[0] + delta[0] * scale,
        base[1] + delta[1] * scale,
        base[2] + delta[2] * scale,
    };
}

double dot(const Vec3& a, const Vec3& b) {
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

Vec3 subtract(const Vec3& a, const Vec3& b) {
    return {a[0] - b[0], a[1] - b[1], a[2] - b[2]};
}

// Both the step and the occupied cell centers are relative to the start.
std::optional<double> backoff_clearance(
    const Vec3& step, const std::vector<Vec3>& obstacles, double clearance_sq) {
    const double length_sq = dot(step, step);
    double nearest_sq = std::numeric_limits<double>::infinity();
    for (const auto& obstacle : obstacles) {
        const Vec3 delta = subtract(obstacle, step);
        const double end_sq = dot(delta, delta);
        if (end_sq <= clearance_sq) {
            return std::nullopt;
        }
        // Allow leaving the initial trigger sphere, including a tangent step.
        // Reject an interior minimum if the step enters or deepens a violation.
        const double projection = dot(obstacle, step);
        if (projection > 0.0 && projection < length_sq) {
            const Vec3 closest = add_scaled(obstacle, step, -projection / length_sq);
            const double closest_sq = dot(closest, closest);
            if (closest_sq <= clearance_sq && closest_sq < dot(obstacle, obstacle)) {
                return std::nullopt;
            }
        }
        nearest_sq = std::min(nearest_sq, end_sq);
    }
    return std::sqrt(nearest_sq);
}

}  // namespace

std::array<int, 4> sanitize_bbox_xyxy(
    const std::array<double, 4>& bbox,
    int width,
    int height) {
    if (width < 0 || height < 0) {
        throw std::invalid_argument("image width and height must be non-negative");
    }
    double x1 = bbox[0];
    double y1 = bbox[1];
    double x2 = bbox[2];
    double y2 = bbox[3];
    if (x2 < x1) {
        std::swap(x1, x2);
    }
    if (y2 < y1) {
        std::swap(y1, y2);
    }

    int ix1 = static_cast<int>(std::floor(x1));
    int iy1 = static_cast<int>(std::floor(y1));
    int ix2 = static_cast<int>(std::ceil(x2));
    int iy2 = static_cast<int>(std::ceil(y2));
    ix1 = static_cast<int>(clamp(ix1, 0, width));
    iy1 = static_cast<int>(clamp(iy1, 0, height));
    ix2 = static_cast<int>(clamp(ix2, 0, width));
    iy2 = static_cast<int>(clamp(iy2, 0, height));
    if (ix2 <= ix1) {
        ix2 = std::min(width, ix1 + 1);
    }
    if (iy2 <= iy1) {
        iy2 = std::min(height, iy1 + 1);
    }
    return {ix1, iy1, ix2, iy2};
}

std::array<double, 4> bbox_side_front_roi(
    const std::array<double, 4>& bbox,
    const std::string& side,
    double side_ratio,
    double front_ratio) {
    const double x1 = bbox[0];
    const double y1 = bbox[1];
    const double x2 = bbox[2];
    const double y2 = bbox[3];
    const double width = std::max(1.0, x2 - x1);
    const double height = std::max(1.0, y2 - y1);
    if (side == "right") {
        return {
            x2 - width * side_ratio,
            y1,
            x2,
            y1 + height * front_ratio,
        };
    }
    return {
        x1,
        y1,
        x1 + width * side_ratio,
        y1 + height * front_ratio,
    };
}

Vec2 body_xy_to_world_delta(double forward_m, double left_m, double yaw) {
    return {
        std::cos(yaw) * forward_m - std::sin(yaw) * left_m,
        std::sin(yaw) * forward_m + std::cos(yaw) * left_m,
    };
}

PlanarAxes planar_axes_from_bearing(
    const Vec3& origin,
    const Vec3& target,
    double fallback_yaw) {
    const Vec3 delta = {
        target[0] - origin[0],
        target[1] - origin[1],
        0.0,
    };
    const double norm = std::hypot(delta[0], delta[1]);
    if (!std::isfinite(norm) || norm < 1e-6) {
        return planar_axes_from_yaw(fallback_yaw);
    }
    Vec3 forward = {
        delta[0] / (norm + kNormEpsilon),
        delta[1] / (norm + kNormEpsilon),
        0.0,
    };
    const double yaw = std::atan2(forward[1], forward[0]);
    Vec3 left = normalize_planar({-forward[1], forward[0], 0.0});
    return {forward, left, yaw};
}

Vec3 robot_point_to_world(
    const Vec3& point,
    const Pose6& current_state,
    bool degrees,
    const std::string& point_order_in,
    const Vec3& point_axis_signs) {
    if (point_order_in.size() != 3 ||
        point_order_in.find('X') == std::string::npos ||
        point_order_in.find('Y') == std::string::npos ||
        point_order_in.find('Z') == std::string::npos) {
        throw std::invalid_argument("point_order_in must be a permutation of XYZ");
    }

    auto component = [&](char axis) {
        return point[point_order_in.find(axis)];
    };
    Vec3 camera = {
        component('X') * point_axis_signs[0],
        component('Y') * point_axis_signs[1],
        component('Z') * point_axis_signs[2],
    };

    double roll = current_state[3];
    double pitch = current_state[4];
    double yaw = current_state[5];
    if (degrees) {
        const double scale = kPi / 180.0;
        roll *= scale;
        pitch *= scale;
        yaw *= scale;
    }

    const double cr = std::cos(roll);
    const double sr = std::sin(roll);
    const double cp = std::cos(pitch);
    const double sp = std::sin(pitch);
    const double cy = std::cos(yaw);
    const double sy = std::sin(yaw);

    const double r00 = cy * cp;
    const double r01 = cy * sp * sr - sy * cr;
    const double r02 = cy * sp * cr + sy * sr;
    const double r10 = sy * cp;
    const double r11 = sy * sp * sr + cy * cr;
    const double r12 = sy * sp * cr - cy * sr;
    const double r20 = -sp;
    const double r21 = cp * sr;
    const double r22 = cp * cr;

    return {
        r00 * camera[0] + r01 * camera[1] + r02 * camera[2] + current_state[0],
        r10 * camera[0] + r11 * camera[1] + r12 * camera[2] + current_state[1],
        r20 * camera[0] + r21 * camera[1] + r22 * camera[2] + current_state[2],
    };
}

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
    double stable_height) {
    const Vec3 origin = {current_state[0], current_state[1], current_state[2]};
    const PlanarAxes axes = planar_axes_from_bearing(
        origin, bearing_world, current_state[5]);
    const double outward_extra = std::max(d_side, half_width_m);
    Vec3 target = point_world;

    if (mission_type == 1) {
        if (direction == "left") {
            const double side_total = half_width_m + outward_extra;
            target = add_scaled(add_scaled(point_world, axes.left, side_total), axes.forward, d_forward);
        } else if (direction == "right") {
            const double side_total = half_width_m + outward_extra;
            target = add_scaled(add_scaled(point_world, axes.left, -side_total), axes.forward, d_forward);
        } else if (direction == "up" || direction == u8"上方") {
            target = add_scaled(point_world, axes.forward, 0.2);
            target[2] += half_height_m + 0.8;
        }
    } else if (mission_type == 2) {
        if (direction == "left" || direction == u8"左") {
            const double side_total = half_width_m + outward_extra;
            target = add_scaled(
                add_scaled(point_world, axes.left, side_total),
                axes.forward,
                d_forward + 1.5);
        } else if (direction == "right" || direction == u8"右") {
            const double side_total = half_width_m + outward_extra;
            target = add_scaled(
                add_scaled(point_world, axes.left, -side_total),
                axes.forward,
                d_forward + 1.5);
        }
    } else if (mission_type == 3) {
        target = point_world;
        if (is_stable) {
            target[2] = stable_height;
        }
        target = add_scaled(target, axes.forward, 1.5);
    }

    return {
        target[0],
        target[1],
        target[2],
        current_state[3],
        current_state[4],
        pose_yaw,
    };
}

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
    double stable_height) {
    Pose6 target = has_default_target ? default_target : object_pose;
    if (nav_mode == "side") {
        double default_lateral = 0.0;
        double default_forward = -safe_distance;
        if (has_default_target) {
            const Vec3 delta = {
                default_target[0] - object_pose[0],
                default_target[1] - object_pose[1],
                default_target[2] - object_pose[2],
            };
            default_lateral = std::abs(
                delta[0] * left_world[0] +
                delta[1] * left_world[1] +
                delta[2] * left_world[2]);
            default_forward =
                delta[0] * forward_world[0] +
                delta[1] * forward_world[1] +
                delta[2] * forward_world[2];
        }
        const double lateral = std::max(requested_distance, default_lateral);
        const double sign = side == "left" ? 1.0 : -1.0;
        for (int index = 0; index < 3; ++index) {
            target[index] = object_pose[index]
                + sign * lateral * left_world[index]
                + default_forward * forward_world[index];
        }
        if (is_stable) {
            target[2] = stable_height;
        }
    } else if (nav_mode == "above") {
        double default_forward = 0.2;
        double default_vertical = 0.8;
        if (has_default_target) {
            const Vec3 delta = {
                default_target[0] - object_pose[0],
                default_target[1] - object_pose[1],
                default_target[2] - object_pose[2],
            };
            default_forward =
                delta[0] * forward_world[0] +
                delta[1] * forward_world[1] +
                delta[2] * forward_world[2];
            default_vertical = std::max(0.0, delta[2]);
        }
        const double vertical = std::max(requested_distance, default_vertical);
        for (int index = 0; index < 3; ++index) {
            target[index] = object_pose[index] + default_forward * forward_world[index];
        }
        target[2] = object_pose[2] + vertical;
    } else if (nav_mode == "front") {
        const double keep_distance = std::max(safe_distance, requested_distance);
        for (int index = 0; index < 3; ++index) {
            target[index] = object_pose[index] - keep_distance * forward_world[index];
        }
        if (is_stable) {
            target[2] = stable_height;
        }
    } else {
        throw std::invalid_argument("nav_mode must be side, above, or front");
    }
    return target;
}

std::optional<BackoffSelection> select_directional_backoff(
    const Pose6& current_state,
    const std::vector<Vec3>& near_3d,
    const std::vector<Vec3>& obstacles,
    const BackoffOptions& options) {
    const double distance = options.back_distance;
    if (near_3d.empty() || distance <= 0.0) {
        return std::nullopt;
    }

    const Vec3 origin{current_state[0], current_state[1], current_state[2]};
    const double clearance_sq = options.clearance * options.clearance;
    // Every endpoint is at most distance + clearance from a trigger point.
    // Beyond this radius a cell can neither be nearest nor touch the segment.
    const double radius = 2.0 * distance + options.clearance;
    std::vector<Vec3> local_obstacles;
    for (const auto& obstacle : obstacles) {
        const Vec3 offset = subtract(obstacle, origin);
        if (dot(offset, offset) <= radius * radius) {
            local_obstacles.push_back(offset);
        }
    }
    if (local_obstacles.empty()) {
        return std::nullopt;
    }

    std::optional<BackoffSelection> best;
    const double bottom = origin[2] - distance;
    const double top = origin[2] + distance;
    // Keep 32 azimuths at the equator and scale the count with circumference.
    constexpr int kQuadrantSteps = 8;
    const auto sample_ring = [&](double z) {
        if (!std::isfinite(z) || !(z >= bottom && z <= top) ||
            (options.minimum_height && z < *options.minimum_height) ||
            (options.maximum_height && z >= *options.maximum_height)) {
            return;
        }
        const double horizontal = std::sqrt((top - z) * (z - bottom));
        const int quadrant = static_cast<int>(std::lround(kQuadrantSteps * horizontal / distance));
        const int count = horizontal == 0.0 ? 1 : 4 * std::max(1, quadrant);
        for (int index = 0; index < count; ++index) {
            const double angle = 2.0 * kPi * index / count;
            const Vec3 candidate{origin[0] + horizontal * std::cos(angle),
                                 origin[1] + horizontal * std::sin(angle), z};
            const Vec3 step = subtract(candidate, origin);
            const auto nearest = backoff_clearance(step, local_obstacles, clearance_sq);
            if (!nearest) {
                continue;
            }

            double sum = 0.0;
            for (const auto& obstacle : near_3d) {
                const Vec3 delta = subtract(candidate, obstacle);
                sum += std::sqrt(dot(delta, delta));
            }
            const double mean = sum / static_cast<double>(near_3d.size());
            const double score = options.primary_weight * nearest.value() +
                                 options.secondary_weight * mean;
            if (!best || score > best->combined_score) {
                best = BackoffSelection{
                    {candidate[0], candidate[1], z, 0.0, 0.0, current_state[5]},
                    *nearest, mean, score};
            }
        }
    };

    if (options.stable_height) {
        sample_ring(*options.stable_height);
    } else {
        sample_ring(origin[2]);
        for (int level = 1; level <= kQuadrantSteps; ++level) {
            const double dz = distance * std::sin(0.5 * kPi * level / kQuadrantSteps);
            sample_ring(origin[2] + dz);
            sample_ring(origin[2] - dz);
        }
    }
    return best;
}

}  // namespace diff_exec
