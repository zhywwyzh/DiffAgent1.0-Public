#pragma once

#include "diff_exec/algorithms/pixel_to_world.hpp"
#include "diff_exec/types/parsed_command.hpp"

#include <array>
#include <optional>
#include <string>
#include <vector>

#include <opencv2/core/mat.hpp>

namespace diff_exec {

// All world geometry is computed before the visual request.
struct IndexedPoint {
    std::string mark;
    int u, v;
    Vec3 surface;
    Vec3 waypoint;
    std::array<double, 4> tile;
};

struct IndexedRequest {
    cv::Mat image;
    std::string prompt, grammar;
    std::vector<IndexedPoint> points;
};

IndexedRequest prepare_indexed_waypoint(const cv::Mat& image, const std::vector<Vec3>& cloud,
                                        const Pose6& pose, const pixel_to_world::CameraIntrinsics& camera,
                                        double max_range, const ParsedCommand& command,
                                        double offset, const cv::Mat* depth_mm = nullptr);

// An empty result means an explicit rejection. Invalid replies throw.
std::optional<IndexedPoint> parse_indexed_waypoint(const IndexedRequest& request,
                                                   const std::string& reply);

}  // namespace diff_exec
