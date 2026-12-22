#include "diff_exec/algorithms/indexed_waypoint.hpp"

#include <algorithm>
#include <cassert>
#include <cmath>
#include <iomanip>
#include <sstream>
#include <stdexcept>

#include <opencv2/core.hpp>

namespace {
using namespace diff_exec;

constexpr pixel_to_world::CameraIntrinsics camera{400, 400, 320, 240};
constexpr Pose6 pose{1, 2, 3, 0, 0, 0};
const cv::Mat rgb(480, 640, CV_8UC3, cv::Scalar::all(0));

void checkPoint(const Vec3& actual, const Vec3& expected) {
    for (int i = 0; i < 3; ++i) assert(std::abs(actual[i] - expected[i]) < 1e-9);
}

void denseRelations() {
    // D7 samples (320,256) on a plane 2.004 m ahead. Keep the surface at
    // full precision while the model selects a centimeter-precision waypoint.
    const cv::Mat depth(rgb.size(), CV_16UC1, cv::Scalar(2004));
    ParsedCommand cmd;
    cmd.object_name = "chair";
    auto request = [&](const std::string& mode, double offset, const std::string& side = "") {
        cmd.nav_mode = mode;
        cmd.side = side;
        return prepare_indexed_waypoint(rgb, {}, pose, camera, 5, cmd, offset, &depth);
    };
    auto center = [](const IndexedRequest& req) {
        const auto hit = std::find_if(req.points.begin(), req.points.end(),
                                      [](const IndexedPoint& p) { return p.mark == "D7"; });
        assert(hit != req.points.end() && hit->u == 320 && hit->v == 256);
        checkPoint(hit->surface, {3.004, 2, 2.91984});
        return hit->waypoint;
    };
    const auto basic = request("basic", 0.8);
    assert(basic.points.size() == 78);
    assert(basic.points.front().mark == "A1" && basic.points.back().mark == "F13");
    assert(basic.image.size() == cv::Size(1280, 960));
    assert(cv::countNonZero(basic.image.reshape(1)) > 0);
    assert(cv::countNonZero(rgb.reshape(1)) == 0);
    assert(cv::countNonZero(depth != 2004) == 0);
    checkPoint(center(basic), {2.204, 2, 3});
    checkPoint(center(request("front", 1.2)), {1.804, 2, 3});
    checkPoint(center(request("side", 0.7, "left")), {3.004, 2.7, 3});
    checkPoint(center(request("side", 0.7, "right")), {3.004, 1.3, 3});
    const auto above = request("above", 0.95);
    checkPoint(center(above), {3.004, 2, 3.86984});

    const std::string reply = R"({"visible":true,"mark":"D7","waypoint":[3.0,2.0,3.87]})";
    std::ostringstream quoted;
    quoted << std::quoted(reply);
    assert(above.grammar.find(quoted.str()) != std::string::npos);
    assert(basic.grammar.find(quoted.str()) == std::string::npos);
    const auto hit = parse_indexed_waypoint(above, reply);
    assert(hit && hit->mark == "D7");
    checkPoint(hit->surface, {3.004, 2, 2.91984});
    checkPoint(hit->waypoint, {3, 2, 3.87});
    assert(!parse_indexed_waypoint(above, R"({"visible":false,"waypoint":null})"));
    for (const auto& invalid : {
             reply + " extra", std::string("false"),
             std::string(R"({"visible":true,"mark":"Z7","waypoint":[3.0,2.0,3.87]})"),
             std::string(R"({"visible":true,"mark":"D7","waypoint":[3.0,2.0,3.88]})")}) {
        try {
            parse_indexed_waypoint(above, invalid);
            assert(false);
        } catch (const std::runtime_error&) {}
    }
}

void sparseAndDenseInputs() {
    ParsedCommand cmd;
    cmd.object_name = "chair";
    cmd.nav_mode = "front";
    std::vector<Vec3> cloud;
    for (int u = 316; u <= 326; ++u) {
        for (double z : {4.0, 2.0})
            cloud.push_back({z, (320-u)*z/400, (240-255)*z/400});
    }
    const auto sparse = prepare_indexed_waypoint(rgb, cloud, {}, camera, 5, cmd, 0.8);
    assert(sparse.points.size() == 1 && sparse.points.front().mark == "D7");
    checkPoint(sparse.points.front().surface, {2, -0.005, -0.075});

    // Only sparse projection clips at the sensor range. Dense marks remain selectable.
    const cv::Mat farDepth(rgb.size(), CV_16UC1, cv::Scalar(8000));
    const auto far = prepare_indexed_waypoint(rgb, cloud, {}, camera, 5, cmd, 0.8, &farDepth);
    const auto hit = parse_indexed_waypoint(far, R"({"visible":true,"mark":"D7","waypoint":[7.2,0.0,0.0]})");
    assert(hit);
    checkPoint(hit->surface, {8, 0, -0.32});
    checkPoint(hit->waypoint, {7.2, 0, 0});
    try {
        prepare_indexed_waypoint(rgb, {hit->surface}, {}, camera, 5, cmd, 0.8);
        assert(false);
    } catch (const std::runtime_error& error) {
        assert(std::string(error.what()) == "no projected depth");
    }

    const cv::Mat emptyDepth(rgb.size(), CV_16UC1, cv::Scalar(0));
    try {
        prepare_indexed_waypoint(rgb, cloud, {}, camera, 5, cmd, 0.8, &emptyDepth);
        assert(false);  // A valid cloud must never replace missing dense measurements.
    } catch (const std::runtime_error&) {}
}
}  // namespace

int main() {
    denseRelations();
    sparseAndDenseInputs();
}
