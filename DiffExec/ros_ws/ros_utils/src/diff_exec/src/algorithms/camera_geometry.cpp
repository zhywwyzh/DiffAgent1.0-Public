#include "diff_exec/algorithms/camera_geometry.hpp"

#include <algorithm>
#include <cmath>

namespace diff_exec {
namespace {

constexpr double kEpsilon = 1e-12;

Vec3 normalize(const Vec3& value) {
    const double norm = std::sqrt(
        value[0] * value[0] + value[1] * value[1] + value[2] * value[2]);
    return {
        value[0] / (norm + kEpsilon),
        value[1] / (norm + kEpsilon),
        value[2] / (norm + kEpsilon),
    };
}

Vec3 multiply(const Mat3& matrix, const Vec3& value) {
    return {
        matrix[0] * value[0] + matrix[1] * value[1] + matrix[2] * value[2],
        matrix[3] * value[0] + matrix[4] * value[1] + matrix[5] * value[2],
        matrix[6] * value[0] + matrix[7] * value[1] + matrix[8] * value[2],
    };
}

int clamp_int(int value, int lower, int upper) {
    return std::max(lower, std::min(upper, value));
}

struct Meters {
    double value;
};

struct SquaredMeters {
    double value;
};

Meters distanceFromCamera(const Vec3& point, const CameraPose& camera) {
    const double dx = point[0] - camera.value[0];
    const double dy = point[1] - camera.value[1];
    const double dz = point[2] - camera.value[2];
    const SquaredMeters squared{dx * dx + dy * dy + dz * dz};
    // Squaring the threshold can change strict comparisons at the boundary.
    return Meters{std::sqrt(squared.value)};
}

class DepthStatistics final {
 public:
    explicit DepthStatistics(double allow_min_depth) : allow_min_depth_(allow_min_depth) {}

    void observe(Meters distance) {
        const double value = distance.value;
        if (std::isfinite(value) && value > 0.1 + 1e-6) {
            ++valid_count_;
            if (value < allow_min_depth_) ++close_count_;
        }
    }

    DepthBackoffDecision finish(double back_percent) const {
        if (valid_count_ == 0) return {false, 0, 0.0};
        const double close_ratio =
            static_cast<double>(close_count_) / static_cast<double>(valid_count_);
        return {close_ratio > back_percent, valid_count_, close_ratio};
    }

 private:
    double allow_min_depth_;
    int valid_count_ = 0;
    int close_count_ = 0;
};

}  // namespace

Vec3 quaternion_to_euler(double x, double y, double z, double w) {
    const double t0 = 2.0 * (w * x + y * z);
    const double t1 = 1.0 - 2.0 * (x * x + y * y);
    const double roll = std::atan2(t0, t1);
    const double t2 = std::max(-1.0, std::min(1.0, 2.0 * (w * y - z * x)));
    const double pitch = std::asin(t2);
    const double t3 = 2.0 * (w * z + x * y);
    const double t4 = 1.0 - 2.0 * (y * y + z * z);
    const double yaw = std::atan2(t3, t4);
    return {roll, pitch, yaw};
}

Quaternion4 euler_to_quaternion(double roll, double pitch, double yaw) {
    const double cy = std::cos(yaw * 0.5);
    const double sy = std::sin(yaw * 0.5);
    const double cp = std::cos(pitch * 0.5);
    const double sp = std::sin(pitch * 0.5);
    const double cr = std::cos(roll * 0.5);
    const double sr = std::sin(roll * 0.5);
    return {
        sr * cp * cy - cr * sp * sy,
        cr * sp * cy + sr * cp * sy,
        cr * cp * sy - sr * sp * cy,
        cr * cp * cy + sr * sp * sy,
    };
}

Mat3 euler_rpy_to_matrix(double roll, double pitch, double yaw) {
    const double sr = std::sin(roll);
    const double cr = std::cos(roll);
    const double sp = std::sin(pitch);
    const double cp = std::cos(pitch);
    const double sy = std::sin(yaw);
    const double cy = std::cos(yaw);
    return {
        cy * cp,
        cy * sp * sr - sy * cr,
        cy * sp * cr + sy * sr,
        sy * cp,
        sy * sp * sr + cy * cr,
        sy * sp * cr - cy * sr,
        -sp,
        cp * sr,
        cp * cr,
    };
}

Vec3 backproject_pixel(
    double u,
    double v,
    double depth_value,
    double fx,
    double fy,
    double cx,
    double cy,
    bool range_mode) {
    Vec3 direction = {(u - cx) / fx, (v - cy) / fy, 1.0};
    if (range_mode) {
        direction = normalize(direction);
    }
    return {
        direction[0] * depth_value,
        direction[1] * depth_value,
        direction[2] * depth_value,
    };
}

std::array<int, 4> depth_bbox_inner_bounds(
    const std::array<double, 4>& bbox,
    int width,
    int height) {
    int x1 = clamp_int(static_cast<int>(std::nearbyint(bbox[0])), 0, width - 1);
    int y1 = clamp_int(static_cast<int>(std::nearbyint(bbox[1])), 0, height - 1);
    int x2 = clamp_int(static_cast<int>(std::nearbyint(bbox[2])), 0, width - 1);
    int y2 = clamp_int(static_cast<int>(std::nearbyint(bbox[3])), 0, height - 1);
    int x0 = (x2 - x1) / 4 + x1;
    int x1b = (x1 - x2) / 4 + x2 + 1;
    int y0 = (y2 - y1) / 4 + y1;
    int y1b = (y1 - y2) / 4 + y2 + 1;
    x0 = clamp_int(x0, 0, width - 1);
    y0 = clamp_int(y0, 0, height - 1);
    x1b = clamp_int(x1b, 0, width);
    y1b = clamp_int(y1b, 0, height);
    if (x1b <= x0 || y1b <= y0) {
        x0 = x1;
        y0 = y1;
        x1b = std::min(width, x2 + 1);
        y1b = std::min(height, y2 + 1);
    }
    return {x0, y0, x1b, y1b};
}

AdjustedDepth adjusted_depth_value(
    double depth_raw,
    double safe_distance,
    double depth_scale,
    bool safe_distance_enabled,
    bool pass_through) {
    double value = 0.0;
    bool next_enabled = safe_distance_enabled;
    if (depth_raw > 2.0 + 1e-6 && safe_distance_enabled && !pass_through) {
        value = (depth_raw - safe_distance) * depth_scale;
    } else {
        value = (depth_raw - safe_distance * 0.5) * depth_scale;
        if (!pass_through) {
            next_enabled = true;
        }
    }
    return {std::max(value, 0.0), next_enabled};
}

Vec3 pixel_direction_world(
    double px,
    double py,
    double fx,
    double fy,
    double cx,
    double cy,
    const Mat3& rotation_world_camera) {
    const double fx_safe = std::abs(fx) > kEpsilon ? fx : kEpsilon;
    const double fy_safe = std::abs(fy) > kEpsilon ? fy : kEpsilon;
    const Vec3 optical = normalize({
        (px - cx) / fx_safe,
        (py - cy) / fy_safe,
        1.0,
    });
    const Vec3 camera = {optical[2], -optical[0], -optical[1]};
    return normalize(multiply(rotation_world_camera, camera));
}

Vec3 safe_distance_point(
    const Vec3& bearing_world,
    const Pose6& camera_state,
    double raw_depth,
    double safe_distance,
    bool apply_safe_distance,
    double depth_scale,
    bool pass_through,
    bool stable,
    double stable_height) {
    const Vec3 camera_xyz = {camera_state[0], camera_state[1], camera_state[2]};
    const Vec3 delta = {
        bearing_world[0] - camera_xyz[0],
        bearing_world[1] - camera_xyz[1],
        bearing_world[2] - camera_xyz[2],
    };
    const double distance = std::sqrt(
        delta[0] * delta[0] + delta[1] * delta[1] + delta[2] * delta[2]);
    Vec3 direction{};
    if (!std::isfinite(distance) || distance <= 1e-6) {
        const Mat3 rotation = euler_rpy_to_matrix(
            camera_state[3], camera_state[4], camera_state[5]);
        direction = normalize({rotation[0], rotation[3], rotation[6]});
    } else {
        direction = {delta[0] / distance, delta[1] / distance, delta[2] / distance};
    }
    const AdjustedDepth adjusted = adjusted_depth_value(
        raw_depth,
        safe_distance,
        depth_scale,
        apply_safe_distance,
        pass_through);
    Vec3 point = {
        camera_xyz[0] + direction[0] * adjusted.value,
        camera_xyz[1] + direction[1] * adjusted.value,
        camera_xyz[2] + direction[2] * adjusted.value,
    };
    if (stable) {
        point[2] = stable_height;
    }
    return point;
}

std::vector<Vec3> filter_near_points(
    const std::vector<Vec3>& points,
    const Vec3& current_xyz,
    double safe_distance) {
    const double squared_limit = safe_distance * safe_distance;
    std::vector<Vec3> result;
    result.reserve(points.size());
    for (const Vec3& point : points) {
        const double dx = point[0] - current_xyz[0];
        const double dy = point[1] - current_xyz[1];
        const double dz = point[2] - current_xyz[2];
        if (dx * dx + dy * dy + dz * dz <= squared_limit) {
            result.push_back(point);
        }
    }
    return result;
}

DepthBackoffDecision depth_backoff_decision(
    const std::vector<double>& depth_values,
    double allow_min_depth,
    double back_percent) {
    DepthStatistics stats(allow_min_depth);
    for (double value : depth_values) {
        stats.observe(Meters{value});
    }
    return stats.finish(back_percent);
}

DepthBackoffDecision cloud_depth_backoff_decision(
    const std::vector<Vec3>& cloud_world,
    const CameraPose& camera,
    double allow_min_depth,
    double back_percent) {
    DepthStatistics stats(allow_min_depth);
    for (const auto& point : cloud_world) {
        stats.observe(distanceFromCamera(point, camera));
    }
    return stats.finish(back_percent);
}

}  // namespace diff_exec
