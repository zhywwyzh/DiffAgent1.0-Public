#pragma once

#include "diff_exec/algorithms/geometry.hpp"

#include <array>
#include <cstddef>
#include <string>
#include <vector>

namespace diff_exec::pixel_to_world {

struct DoubleImage {
    int height = 0;
    int width = 0;
    std::vector<double> data;
    double at(int y, int x) const {
        return data[static_cast<std::size_t>(y) * width + x];
    }
};

struct ByteImage {
    int height = 0;
    int width = 0;
    std::vector<unsigned char> data;
    bool at(int y, int x) const {
        return data[static_cast<std::size_t>(y) * width + x] != 0;
    }
};

struct Region {
    std::string kind = "bbox";
    double u = 0.0;
    double v = 0.0;
    std::array<double, 4> bbox{};
    bool has_bbox = false;
    ByteImage mask;
};

struct CameraIntrinsics {
    double fx = 0.0;
    double fy = 0.0;
    double cx = 0.0;
    double cy = 0.0;
};

struct Config {
    std::string source = "cloud";
    bool use_intrinsics = true;
    double fov_h = 0.0;
    double fov_v = 0.0;
    double safe_distance = 0.0;
    bool safe_enabled = true;
    int mission_type = 1;
    bool stable = false;
    double stable_height = 0.0;
    double max_overdepth = 1.0;
    double cloud_max_range = 5.0;
    double depth_valid_max_range = 5.0;
    double depth_valid_margin = 0.0;
    int ray_grid = 1;
    double ray_max_distance = 0.1;
    int ray_min_hits = 1;
    double depth_scale = 1.0;
    int window = 0;
    bool range_mode = false;
    bool average_depth = true;
    double percent_point = 0.2;
    bool use_median = false;
};

struct Candidate {
    std::string source;
    diff_exec::Vec3 adjusted_point_world{};
    diff_exec::Vec3 bearing_reference_point_world{};
    double raw_depth = 0.0;
    bool over_edge = false;
    bool match_ok = true;
    double overdepth_ratio = 0.0;
    double half_width_m = 0.0;
    double half_height_m = 0.0;
    bool safe_enabled = true;
    int mix_valid_count = 0;
    int mix_total_count = 0;
    double mix_valid_ratio = 0.0;
    double mix_required_ratio = 1.0;
    int patch_count = 0;
    int valid_count = 0;
    int ray_hit_count = 0;
    int selected_count = 0;
    std::string fallback = "none";
};

Candidate estimate_world_candidate(
    const Region& region,
    const DoubleImage& depth,
    const std::vector<diff_exec::Vec3>& cloud,
    int rgb_height,
    int rgb_width,
    const CameraIntrinsics& depth_camera,
    const CameraIntrinsics& color_camera,
    const diff_exec::Pose6& camera_state,
    const Config& config);

}  // namespace diff_exec::pixel_to_world
