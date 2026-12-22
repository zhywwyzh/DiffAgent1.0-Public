#pragma once

#include "diff_exec/algorithms/pixel_to_world.hpp"

namespace diff_exec {

struct TopEstimationConfig {
    double voxel_size = 0.04;
    double cluster_radius = 0.18;
    double depth_band = 0.40;
    double support_radius = 0.14;
    double upper_fraction = 0.20;
    double bbox_expand_ratio = 0.10;
    double bbox_expand_max_m = 0.20;
    int min_points = 12;
    int min_top_points = 3;
};

struct TopEstimate {
    bool valid = false;
    Vec3 position{};
    int unique_points = 0;
    int target_points = 0;
    int upper_points = 0;
    int support_points = 0;
    int expanded_points = 0;
    bool plane_fitted = false;
    double plane_residual = 0.0;
    std::string reason = "not_estimated";
};

bool valid_top_estimation_config(const TopEstimationConfig& config);

// Input must be one fresh world-frame scan, not duplicated accumulated scans.
// This measures observed geometry; it never branches on an object name.
TopEstimate estimate_object_top(
    const std::vector<Vec3>& cloud, const std::array<double, 4>& bbox,
    int image_width, int image_height, const pixel_to_world::CameraIntrinsics& camera,
    const Pose6& camera_pose, double max_range, const TopEstimationConfig& config);

}  // namespace diff_exec
