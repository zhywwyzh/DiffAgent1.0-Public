#include "diff_exec/algorithms/pixel_to_world.hpp"

#include "diff_exec/algorithms/geometry.hpp"
#include "diff_exec/algorithms/camera_geometry.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <limits>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace diff_exec::pixel_to_world {
namespace {

constexpr double kEpsilon = 1e-12;
constexpr double kDepthMaximum = 5.0;

double vec_norm(const diff_exec::Vec3& value) {
    return std::sqrt(value[0] * value[0] + value[1] * value[1] + value[2] * value[2]);
}

diff_exec::Vec3 vec_add(const diff_exec::Vec3& a, const diff_exec::Vec3& b) {
    return {a[0] + b[0], a[1] + b[1], a[2] + b[2]};
}

diff_exec::Vec3 vec_sub(const diff_exec::Vec3& a, const diff_exec::Vec3& b) {
    return {a[0] - b[0], a[1] - b[1], a[2] - b[2]};
}

diff_exec::Vec3 vec_scale(const diff_exec::Vec3& value, double factor) {
    return {value[0] * factor, value[1] * factor, value[2] * factor};
}

double vec_dot(const diff_exec::Vec3& a, const diff_exec::Vec3& b) {
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

diff_exec::Vec3 vec_normalize(const diff_exec::Vec3& value) {
    return vec_scale(value, 1.0 / (vec_norm(value) + kEpsilon));
}

diff_exec::Vec3 mat_vec(const diff_exec::Mat3& matrix, const diff_exec::Vec3& value) {
    return {
        matrix[0] * value[0] + matrix[1] * value[1] + matrix[2] * value[2],
        matrix[3] * value[0] + matrix[4] * value[1] + matrix[5] * value[2],
        matrix[6] * value[0] + matrix[7] * value[1] + matrix[8] * value[2],
    };
}

diff_exec::Vec3 mat_t_vec(const diff_exec::Mat3& matrix, const diff_exec::Vec3& value) {
    return {
        matrix[0] * value[0] + matrix[3] * value[1] + matrix[6] * value[2],
        matrix[1] * value[0] + matrix[4] * value[1] + matrix[7] * value[2],
        matrix[2] * value[0] + matrix[5] * value[1] + matrix[8] * value[2],
    };
}

double values_mean(const std::vector<double>& values) {
    double total = 0.0;
    for (double value : values) total += value;
    return total / static_cast<double>(values.size());
}

double values_median(std::vector<double> values) {
    if (values.empty()) throw std::invalid_argument("median input is empty");
    const std::size_t middle = values.size() / 2;
    std::nth_element(values.begin(), values.begin() + static_cast<std::ptrdiff_t>(middle), values.end());
    if (values.size() % 2 != 0) return values[middle];
    const double lower = *std::max_element(values.begin(), values.begin() + static_cast<std::ptrdiff_t>(middle));
    return 0.5 * (lower + values[middle]);
}

diff_exec::Vec3 points_mean(const std::vector<diff_exec::Vec3>& points) {
    diff_exec::Vec3 result{};
    for (const auto& point : points) result = vec_add(result, point);
    return vec_scale(result, 1.0 / static_cast<double>(points.size()));
}

diff_exec::Vec3 points_median(const std::vector<diff_exec::Vec3>& points) {
    diff_exec::Vec3 result{};
    for (int axis = 0; axis < 3; ++axis) {
        std::vector<double> values;
        for (const auto& point : points) values.push_back(point[axis]);
        result[axis] = values_median(std::move(values));
    }
    return result;
}

ByteImage resize_mask(const ByteImage& input, int height, int width) {
    if (input.height == height && input.width == width) return input;
    if (input.height <= 0 || input.width <= 0) throw std::invalid_argument("mask is empty");
    ByteImage output{height, width, std::vector<unsigned char>(static_cast<std::size_t>(height) * width)};
    for (int y = 0; y < height; ++y) {
        const int source_y = std::min(input.height - 1,
            static_cast<int>(std::floor(static_cast<double>(y) * input.height / height)));
        for (int x = 0; x < width; ++x) {
            const int source_x = std::min(input.width - 1,
                static_cast<int>(std::floor(static_cast<double>(x) * input.width / width)));
            output.data[static_cast<std::size_t>(y) * width + x] =
                input.data[static_cast<std::size_t>(source_y) * input.width + source_x];
        }
    }
    return output;
}

double effective_percent(const Config& config, bool cloud) {
    if (config.mission_type == 3) return cloud ? 0.2 : 0.15;
    return config.safe_enabled ? config.percent_point : 0.3;
}

diff_exec::Vec3 optical_point(
    double x, double y, double depth, const CameraIntrinsics& camera,
    int width, int height, const Config& config) {
    if (config.use_intrinsics) {
        const double fx = std::abs(camera.fx) > kEpsilon ? camera.fx : kEpsilon;
        const double fy = std::abs(camera.fy) > kEpsilon ? camera.fy : kEpsilon;
        return {(x - camera.cx) / fx * depth, (y - camera.cy) / fy * depth, depth};
    }
    const double center_x = (width - 1) * 0.5;
    const double center_y = (height - 1) * 0.5;
    diff_exec::Vec3 direction = {
        std::tan(((x - center_x) / std::max(center_x, 1e-9)) * config.fov_h * 0.5),
        std::tan(((y - center_y) / std::max(center_y, 1e-9)) * config.fov_v * 0.5),
        1.0};
    if (config.range_mode) direction = vec_normalize(direction);
    return vec_scale(direction, depth);
}

diff_exec::Vec3 optical_to_camera(const diff_exec::Vec3& point) {
    return {point[2], -point[0], -point[1]};
}

std::vector<std::size_t> nearest_indices(
    const std::vector<double>& values, double fraction, std::size_t minimum = 1) {
    std::vector<std::size_t> indices(values.size());
    for (std::size_t index = 0; index < values.size(); ++index) indices[index] = index;
    std::sort(indices.begin(), indices.end(), [&](std::size_t a, std::size_t b) {
        return values[a] < values[b];
    });
    const std::size_t count = std::max<std::size_t>(
        minimum, static_cast<std::size_t>(static_cast<double>(indices.size()) * fraction));
    indices.resize(std::min(count, indices.size()));
    return indices;
}

std::array<int, 4> inner_bounds(const Region& region, int width, int height) {
    if (!region.has_bbox) throw std::invalid_argument("bbox is None");
    return diff_exec::depth_bbox_inner_bounds(region.bbox, width, height);
}

Candidate estimate_depth(
    const Region& region, const DoubleImage& depth, const CameraIntrinsics& camera,
    const diff_exec::Pose6& state, const Config& config) {
    if (depth.data.empty()) throw std::invalid_argument("depth image is not ready");
    const int ui = static_cast<int>(std::nearbyint(region.u));
    const int vi = static_cast<int>(std::nearbyint(region.v));
    if (ui < 0 || ui >= depth.width || vi < 0 || vi >= depth.height) {
        throw std::invalid_argument("region center is outside the depth image");
    }
    std::vector<double> valid_depths;
    std::vector<std::pair<int, int>> valid_pixels;
    double overdepth_ratio = 0.0;
    bool match_ok = true;
    double x_span = 1.0;
    double y_span = 1.0;
    double raw_depth = 0.0;
    std::optional<diff_exec::Vec3> camera_override;

    if (region.kind == "mask") {
        const auto mask = resize_mask(region.mask, depth.height, depth.width);
        int total = 0;
        int over = 0;
        int min_x = depth.width;
        int max_x = -1;
        int min_y = depth.height;
        int max_y = -1;
        for (int y = 0; y < depth.height; ++y) for (int x = 0; x < depth.width; ++x) {
            if (!mask.at(y, x)) continue;
            ++total;
            min_x = std::min(min_x, x);
            max_x = std::max(max_x, x);
            min_y = std::min(min_y, y);
            max_y = std::max(max_y, y);
            const double value = depth.at(y, x);
            if (std::isfinite(value) && value > kDepthMaximum + 1e-6) ++over;
            if (std::isfinite(value) && value > 0.2 + 1e-6 && value < kDepthMaximum - 1e-6) {
                valid_depths.push_back(value);
                valid_pixels.emplace_back(x, y);
            }
        }
        if (total == 0) throw std::invalid_argument("mask is empty");
        overdepth_ratio = static_cast<double>(over) / total;
        match_ok = overdepth_ratio <= config.max_overdepth;
        x_span = max_x - min_x + 1.0;
        y_span = max_y - min_y + 1.0;
    } else if (config.average_depth) {
        const auto bounds = inner_bounds(region, depth.width, depth.height);
        int total = 0;
        int over = 0;
        for (int y = bounds[1]; y < bounds[3]; ++y) for (int x = bounds[0]; x < bounds[2]; ++x) {
            ++total;
            const double value = depth.at(y, x);
            if (std::isfinite(value) && value > kDepthMaximum + 1e-6) ++over;
            if (std::isfinite(value) && value > 0.2 + 1e-6 && value < kDepthMaximum - 1e-6) {
                valid_depths.push_back(value);
                valid_pixels.emplace_back(x, y);
            }
        }
        overdepth_ratio = total == 0 ? 0.0 : static_cast<double>(over) / total;
        match_ok = overdepth_ratio <= config.max_overdepth;
        x_span = std::max(1.0, region.bbox[2] - region.bbox[0]);
        y_span = std::max(1.0, region.bbox[3] - region.bbox[1]);
    } else if (config.window > 0) {
        std::vector<double> patch;
        for (int y = std::max(0, vi - config.window); y <= std::min(depth.height - 1, vi + config.window); ++y) {
            for (int x = std::max(0, ui - config.window); x <= std::min(depth.width - 1, ui + config.window); ++x) {
                patch.push_back(depth.at(y, x));
            }
        }
        raw_depth = values_median(std::move(patch));
        x_span = std::max(1.0, region.bbox[2] - region.bbox[0]);
        y_span = std::max(1.0, region.bbox[3] - region.bbox[1]);
    } else {
        raw_depth = depth.at(vi, ui);
        x_span = std::max(1.0, region.bbox[2] - region.bbox[0]);
        y_span = std::max(1.0, region.bbox[3] - region.bbox[1]);
    }

    if (config.average_depth || region.kind == "mask") {
        if (valid_depths.empty()) raw_depth = kDepthMaximum + 0.1;
        else {
            const auto selected = nearest_indices(valid_depths, effective_percent(config, false));
            if (config.mission_type == 3) {
                diff_exec::Vec3 weighted{};
                double weight_sum = 0.0;
                for (std::size_t index : selected) {
                    const auto pixel = valid_pixels[index];
                    const auto point = optical_to_camera(optical_point(
                        pixel.first, pixel.second, valid_depths[index], camera,
                        depth.width, depth.height, config));
                    const double weight = 1.0 / (vec_norm(point) + 1e-6);
                    weighted = vec_add(weighted, vec_scale(point, weight));
                    weight_sum += weight;
                }
                camera_override = vec_scale(weighted, 1.0 / (weight_sum + kEpsilon));
                raw_depth = vec_norm(*camera_override);
            } else {
                std::vector<double> selected_depths;
                for (std::size_t index : selected) selected_depths.push_back(valid_depths[index]);
                raw_depth = config.use_median
                    ? values_median(std::move(selected_depths))
                    : values_mean(selected_depths);
            }
        }
    }
    bool over_edge = false;
    if (raw_depth > kDepthMaximum + 1e-6) {
        over_edge = true;
        raw_depth = kDepthMaximum + 0.1;
    }
    const auto adjusted = diff_exec::adjusted_depth_value(
        raw_depth, config.safe_distance, config.depth_scale,
        config.safe_enabled, config.mission_type == 3);
    auto camera_point = optical_to_camera(optical_point(
        region.u, region.v, adjusted.value, camera, depth.width, depth.height, config));
    if (camera_override) camera_point = *camera_override;
    const auto rotation = diff_exec::euler_rpy_to_matrix(state[3], state[4], state[5]);
    const diff_exec::Vec3 translation = {state[0], state[1], state[2]};
    auto world = vec_add(mat_vec(rotation, camera_point), translation);
    if (config.stable) world[2] = config.stable_height;
    double half_width_m = 0.0;
    double half_height_m = 0.0;
    if (config.use_intrinsics) {
        half_width_m = 0.5 * x_span / (std::abs(camera.fx) > kEpsilon ? camera.fx : kEpsilon) * camera_point[0];
        half_height_m = 0.5 * y_span / (std::abs(camera.fy) > kEpsilon ? camera.fy : kEpsilon) * camera_point[0];
    }
    return Candidate{
        "depth", world, world, raw_depth, over_edge, match_ok, overdepth_ratio,
        std::max(0.0, half_width_m), std::max(0.0, half_height_m), adjusted.safe_distance_enabled};
}

struct Projection {
    diff_exec::Vec3 world{};
    diff_exec::Vec3 optical{};
    double u = 0.0;
    double v = 0.0;
    double range = 0.0;
};

std::vector<const Projection*> valid_cloud_pixels(
    const std::vector<Projection>& patch, double max_range) {
    // Accumulated scans share one current RGB view. Keep the front surface per pixel.
    std::map<std::pair<long, long>, const Projection*> nearest;
    for (const auto& point : patch) {
        if (std::isfinite(point.range) && point.range > 0.1 + 1e-6 && point.range <= max_range) {
            auto& best = nearest[{std::lround(point.u), std::lround(point.v)}];
            if (!best || point.optical[2] < best->optical[2]) best = &point;
        }
    }
    std::vector<const Projection*> points;
    points.reserve(nearest.size());
    for (const auto& entry : nearest) points.push_back(entry.second);
    return points;
}

// A missing grid denotes coincident rays. A valid grid can have zero hits.
std::optional<std::vector<const Projection*>> match_cloud_rays(
    const std::vector<const Projection*>& valid_points, const std::array<double, 4>& bounds,
    const CameraIntrinsics& camera, const diff_exec::Mat3& rotation,
    const diff_exec::Vec3& translation, const Config& config) {
    const auto [min_x, min_y, max_x, max_y] = bounds;
    if (max_x <= min_x || max_y <= min_y) return std::nullopt;

    struct Ray {
        diff_exec::Vec3 direction;
        double tan_half_angle_sq = 0.0;
        double best_projection = std::numeric_limits<double>::infinity();
        const Projection* hit = nullptr;
    };
    std::vector<Ray> rays;
    const int grid = config.ray_grid;
    rays.reserve(grid * grid);
    for (int yi = 0; yi < grid; ++yi) for (int xi = 0; xi < grid; ++xi) {
        const double x = min_x + (max_x - min_x) * xi / (grid - 1);
        const double y = min_y + (max_y - min_y) * yi / (grid - 1);
        auto direction = diff_exec::pixel_direction_world(
            x, y, camera.fx, camera.fy, camera.cx, camera.cy, rotation);
        // Remove the normalization epsilon before using dot products as cosines.
        const double norm = vec_norm(direction);
        for (double& component : direction) component /= norm;
        rays.push_back({direction});
    }

    for (auto& ray : rays) {
        double c = -1.0;
        for (const auto& other : rays) {
            if (&ray == &other) continue;
            if (ray.direction == other.direction) return std::nullopt;
            c = std::max(c, vec_dot(ray.direction, other.direction));
        }
        if (c >= 1.0) return std::nullopt;
        ray.tan_half_angle_sq = (1.0 - c) / (1.0 + c);
    }

    const double max_distance_sq = config.ray_max_distance * config.ray_max_distance;
    for (const auto* point : valid_points) {
        const auto delta = vec_sub(point->world, translation);
        const double range_sq = vec_dot(delta, delta);
        Ray* owner = nullptr;
        double best_projection = 1e-6;
        for (auto& ray : rays) {
            // Largest positive projection gives the smallest angle. Row-major order breaks ties.
            const double projection = vec_dot(delta, ray.direction);
            if (projection <= best_projection) continue;
            const double projection_sq = projection * projection;
            const double radius_sq = std::min(max_distance_sq, projection_sq * ray.tan_half_angle_sq);
            if (range_sq - projection_sq <= radius_sq) {
                owner = &ray;
                best_projection = projection;
            }
        }
        if (owner && best_projection < owner->best_projection) {
            owner->best_projection = best_projection;
            owner->hit = point;
        }
    }
    std::vector<const Projection*> hits;
    for (const auto& ray : rays) if (ray.hit) hits.push_back(ray.hit);
    return hits;
}

Candidate estimate_cloud(
    const Region& region, const std::vector<diff_exec::Vec3>& cloud,
    int rgb_height, int rgb_width, const CameraIntrinsics& camera,
    const diff_exec::Pose6& state, const Config& config) {
    if (cloud.empty()) throw std::invalid_argument("point cloud is not ready");
    const auto rotation = diff_exec::euler_rpy_to_matrix(state[3], state[4], state[5]);
    const diff_exec::Vec3 translation = {state[0], state[1], state[2]};
    const diff_exec::Vec3 forward = {rotation[0], rotation[3], rotation[6]};
    std::vector<Projection> patch;
    ByteImage mask;
    if (region.kind == "mask") mask = resize_mask(region.mask, rgb_height, rgb_width);
    const double bx1 = region.has_bbox ? std::max(0.0, std::min(static_cast<double>(rgb_width - 1), region.bbox[0])) : 0.0;
    const double bx2 = region.has_bbox ? std::max(0.0, std::min(static_cast<double>(rgb_width - 1), region.bbox[2])) : 0.0;
    const double by1 = region.has_bbox ? std::max(0.0, std::min(static_cast<double>(rgb_height - 1), region.bbox[1])) : 0.0;
    const double by2 = region.has_bbox ? std::max(0.0, std::min(static_cast<double>(rgb_height - 1), region.bbox[3])) : 0.0;
    for (const auto& world : cloud) {
        if (!std::isfinite(world[0]) || !std::isfinite(world[1]) || !std::isfinite(world[2])) continue;
        const auto camera_point = mat_t_vec(rotation, vec_sub(world, translation));
        const diff_exec::Vec3 optical = {-camera_point[1], -camera_point[2], camera_point[0]};
        if (optical[2] <= 1e-6) continue;
        const double u = camera.fx * optical[0] / optical[2] + camera.cx;
        const double v = camera.fy * optical[1] / optical[2] + camera.cy;
        bool hit = false;
        if (region.kind == "mask") {
            const int x = static_cast<int>(std::nearbyint(u));
            const int y = static_cast<int>(std::nearbyint(v));
            hit = x >= 0 && x < rgb_width && y >= 0 && y < rgb_height && mask.at(y, x);
        } else hit = u >= bx1 && u <= bx2 && v >= by1 && v <= by2;
        if (hit) patch.push_back({world, optical, u, v, vec_norm(optical)});
    }
    int over_count = 0;
    for (const auto& point : patch) if (point.range > config.cloud_max_range) ++over_count;
    const double overdepth_ratio = patch.empty()
        ? 1.0 : static_cast<double>(over_count) / static_cast<double>(patch.size());
    const bool match_ok = overdepth_ratio <= config.max_overdepth;
    auto valid_points = valid_cloud_pixels(patch, config.cloud_max_range);
    const int patch_count = static_cast<int>(patch.size());
    const int valid_count = static_cast<int>(valid_points.size());
    int ray_hit_count = 0;
    bool used_ray_hits = false;
    bool degenerate_grid = false;
    if (config.average_depth && !valid_points.empty() && config.ray_grid > 1) {
        double min_x = bx1;
        double max_x = bx2;
        double min_y = by1;
        double max_y = by2;
        if (region.kind == "mask") {
            min_x = rgb_width;
            max_x = 0.0;
            min_y = rgb_height;
            max_y = 0.0;
            for (int y = 0; y < mask.height; ++y) for (int x = 0; x < mask.width; ++x) if (mask.at(y, x)) {
                min_x = std::min(min_x, static_cast<double>(x));
                max_x = std::max(max_x, static_cast<double>(x));
                min_y = std::min(min_y, static_cast<double>(y));
                max_y = std::max(max_y, static_cast<double>(y));
            }
        }
        auto hits = match_cloud_rays(valid_points, {min_x, min_y, max_x, max_y},
                                     camera, rotation, translation, config);
        if (!hits) {
            degenerate_grid = true;
        } else {
            ray_hit_count = static_cast<int>(hits->size());
            if (ray_hit_count >= config.ray_min_hits) {
                used_ray_hits = true;
                valid_points = std::move(*hits);
            }
        }
    }
    double raw_depth = 0.0;
    diff_exec::Vec3 raw_world{};
    std::vector<diff_exec::Vec3> selected_points;
    int selected_count = 0;
    if (valid_points.empty()) {
        const auto center_direction = diff_exec::pixel_direction_world(
            region.u, region.v, camera.fx, camera.fy, camera.cx, camera.cy, rotation);
        raw_depth = config.cloud_max_range + 0.1;
        raw_world = vec_add(translation, vec_scale(center_direction, raw_depth));
    } else {
        std::vector<double> valid_ranges;
        valid_ranges.reserve(valid_points.size());
        for (const auto* point : valid_points) valid_ranges.push_back(point->range);
        const auto selected = nearest_indices(valid_ranges, effective_percent(config, true), 2);
        selected_count = static_cast<int>(selected.size());
        std::vector<double> ranges;
        for (std::size_t index : selected) {
            selected_points.push_back(valid_points[index]->world);
            ranges.push_back(valid_ranges[index]);
        }
        if (config.mission_type == 3) {
            diff_exec::Vec3 weighted{};
            double weights = 0.0;
            for (std::size_t index = 0; index < selected_points.size(); ++index) {
                const double weight = 1.0 / (ranges[index] + 1e-6);
                weighted = vec_add(weighted, vec_scale(vec_sub(selected_points[index], translation), weight));
                weights += weight;
            }
            const auto delta = vec_scale(weighted, 1.0 / (weights + kEpsilon));
            raw_world = vec_add(translation, delta);
            raw_depth = vec_norm(delta);
        } else if (config.use_median) {
            raw_depth = values_median(ranges);
            raw_world = points_median(selected_points);
        } else {
            raw_depth = values_mean(ranges);
            raw_world = points_mean(selected_points);
        }
    }
    bool over_edge = false;
    if (raw_depth > config.cloud_max_range + 1e-6) {
        over_edge = true;
        raw_depth = config.cloud_max_range + 0.1;
    }
    const auto raw_delta = vec_sub(raw_world, translation);
    const double raw_distance = vec_norm(raw_delta);
    auto direction = !std::isfinite(raw_distance) || raw_distance <= 1e-6
        ? vec_normalize(forward)
        : vec_normalize(raw_delta);
    const auto adjusted = diff_exec::adjusted_depth_value(
        raw_depth, config.safe_distance, config.depth_scale,
        config.safe_enabled, config.mission_type == 3);
    auto point_world = vec_add(translation, vec_scale(direction, adjusted.value));
    if (config.stable) point_world[2] = config.stable_height;
    const auto axes = diff_exec::planar_axes_from_bearing(
        {state[0], state[1], state[2]}, raw_world, state[5]);
    double half_width_m = 0.0;
    double half_height_m = 0.0;
    for (const auto& point : selected_points) {
        const auto delta = vec_sub(point, raw_world);
        half_width_m = std::max(half_width_m, std::abs(vec_dot(delta, axes.left)));
        half_height_m = std::max(half_height_m, std::abs(delta[2]));
    }
    std::string fallback = "none";
    if (patch.empty()) {
        fallback = "empty_bbox_patch";
    } else if (!match_ok) {
        fallback = "too_many_overrange_points";
    } else if (valid_count == 0) {
        fallback = "no_valid_range_points";
    } else if (valid_count < 2) {
        fallback = "insufficient_valid_pixels";
    } else if (degenerate_grid) {
        fallback = "degenerate_ray_grid_use_bbox_points";
    } else if (config.average_depth && config.ray_grid > 1 && !used_ray_hits) {
        fallback = "ray_hits_below_min_use_bbox_points";
    }
    Candidate candidate{
        "cloud", point_world, raw_world, raw_depth, over_edge, match_ok,
        overdepth_ratio, half_width_m, half_height_m, adjusted.safe_distance_enabled};
    candidate.patch_count = patch_count;
    candidate.valid_count = valid_count;
    candidate.ray_hit_count = ray_hit_count;
    candidate.selected_count = selected_count;
    candidate.fallback = std::move(fallback);
    return candidate;
}

void attach_mix_stats(Candidate& candidate, const Region& region,
                      const DoubleImage& depth, const Config& config) {
    if (depth.data.empty()) return;
    int total = 0;
    int valid = 0;
    if (region.kind == "mask") {
        const auto mask = resize_mask(region.mask, depth.height, depth.width);
        for (int y = 0; y < depth.height; ++y) for (int x = 0; x < depth.width; ++x) {
            if (!mask.at(y, x)) continue;
            ++total;
            const double value = depth.at(y, x);
            if (std::isfinite(value) && value > 0.2 + 1e-6 &&
                value < config.depth_valid_max_range - 1e-6) ++valid;
        }
    } else if (region.has_bbox) {
        const auto bounds = inner_bounds(region, depth.width, depth.height);
        for (int y = bounds[1]; y < bounds[3]; ++y) for (int x = bounds[0]; x < bounds[2]; ++x) {
            ++total;
            const double value = depth.at(y, x);
            if (std::isfinite(value) && value > 0.2 + 1e-6 &&
                value < config.depth_valid_max_range - 1e-6) ++valid;
        }
    }
    candidate.mix_valid_count = valid;
    candidate.mix_total_count = total;
    candidate.mix_valid_ratio = total == 0 ? 0.0 : static_cast<double>(valid) / total;
    candidate.mix_required_ratio = std::max(
        0.0, std::min(1.0, effective_percent(config, false) + config.depth_valid_margin));
}

Candidate estimate_candidate(
    const Region& region, const DoubleImage& depth,
    const std::vector<diff_exec::Vec3>& cloud, int rgb_height, int rgb_width,
    const CameraIntrinsics& depth_camera, const CameraIntrinsics& color_camera,
    const diff_exec::Pose6& state, const Config& config) {
    std::vector<std::string> priorities;
    if (config.source == "depth_only") priorities = {"depth"};
    else if (config.source == "cloud_only") priorities = {"cloud"};
    else if (config.source == "depth") priorities = {"depth", "cloud"};
    else if (config.source == "cloud") priorities = {"cloud", "depth"};
    else {
        Candidate stats;
        attach_mix_stats(stats, region, depth, config);
        priorities = stats.mix_valid_ratio >= stats.mix_required_ratio
            ? std::vector<std::string>{"depth", "cloud"}
            : std::vector<std::string>{"cloud", "depth"};
    }
    std::string errors;
    for (const std::string& source : priorities) {
        try {
            auto candidate = source == "depth"
                ? estimate_depth(region, depth, depth_camera, state, config)
                : estimate_cloud(region, cloud, rgb_height, rgb_width, color_camera, state, config);
            if (config.source == "mix") attach_mix_stats(candidate, region, depth, config);
            return candidate;
        } catch (const std::exception& exception) {
            if (!errors.empty()) errors += " / ";
            errors += source + ": " + exception.what();
        }
    }
    throw std::invalid_argument(errors.empty() ? "no valid sensor source" : errors);
}

}  // namespace

Candidate estimate_world_candidate(
    const Region& region,
    const DoubleImage& depth,
    const std::vector<diff_exec::Vec3>& cloud,
    int rgb_height,
    int rgb_width,
    const CameraIntrinsics& depth_camera,
    const CameraIntrinsics& color_camera,
    const diff_exec::Pose6& camera_state,
    const Config& config) {
    return estimate_candidate(
        region, depth, cloud, rgb_height, rgb_width,
        depth_camera, color_camera, camera_state, config);
}

}  // namespace diff_exec::pixel_to_world
