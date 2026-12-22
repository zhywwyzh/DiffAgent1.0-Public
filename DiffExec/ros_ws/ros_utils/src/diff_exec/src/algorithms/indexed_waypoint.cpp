#include "diff_exec/algorithms/indexed_waypoint.hpp"
#include "diff_exec/algorithms/camera_geometry.hpp"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <locale>
#include <sstream>
#include <stdexcept>

#include <json/json.h>
#include <opencv2/imgproc.hpp>

namespace diff_exec {
namespace {
struct Sample {
    int u, v;
    double depth;
    Vec3 world;
};

std::string number(double value, int digits, bool trim = true) {
    if (!std::isfinite(value)) throw std::invalid_argument("nonfinite waypoint");
    std::ostringstream text;
    text.imbue(std::locale::classic());
    text << std::fixed << std::setprecision(digits) << value;
    auto s = text.str();
    if (trim) {
        while (s.back() == '0') s.pop_back();
        if (s.back() == '.') s.push_back('0');
    }
    return s;
}

std::string triple(const Vec3& xyz, int digits, const std::string& sep) {
    return "[" + number(xyz[0], digits) + sep + number(xyz[1], digits) + sep + number(xyz[2], digits) +
           "]";
}

constexpr auto absent = R"({"visible":false,"waypoint":null})";

std::string answer(const IndexedPoint& p) {
    return R"({"visible":true,"mark":")" + p.mark + R"(","waypoint":)" + triple(p.waypoint, 2, ",") +
           "}";
}

// Sparse input keeps the closest return per RGB pixel without filling gaps.
std::vector<Sample> project(const cv::Mat& image, const std::vector<Vec3>& cloud, const Pose6& pose,
                            const pixel_to_world::CameraIntrinsics& cam, double range) {
    const auto rot = euler_rpy_to_matrix(pose[3], pose[4], pose[5]);
    std::vector<int> index(image.total(), -1);
    std::vector<Sample> samples;
    for (const auto& p : cloud) {
        Vec3 local{};
        for (int i = 0; i < 3; ++i)
            for (int j = 0; j < 3; ++j) local[i] += rot[j * 3 + i] * (p[j] - pose[j]);
        if (!(local[0] > 0.35 && std::hypot(local[0], local[1], local[2]) <= range)) continue;
        const double x = cam.cx - cam.fx * local[1] / local[0];
        const double y = cam.cy - cam.fy * local[2] / local[0];
        if (!(x >= 0 && x < image.cols - .5 && y >= 0 && y < image.rows - .5)) continue;
        const int u = std::lround(x), v = std::lround(y);
        auto& id = index[v * image.cols + u];
        if (id < 0) {
            id = static_cast<int>(samples.size());
            samples.push_back({u, v, local[0], p});
        } else if (local[0] < samples[id].depth)
            samples[id] = {u, v, local[0], p};
    }
    std::sort(samples.begin(), samples.end(),
              [](const Sample& a, const Sample& b) { return a.depth < b.depth; });
    return samples;
}

double quantile(const std::vector<const Sample*>& tile, double q) {
    const double pos = q * (tile.size() - 1);
    const double lo = tile[std::floor(pos)]->depth, hi = tile[std::ceil(pos)]->depth;
    return lo + (hi - lo) * (pos - std::floor(pos));
}

void draw_reference(cv::Mat& image, const Sample& ref) {
    const cv::Scalar blue(255, 220, 104), dark(34, 28, 15);
    cv::Point p(2 * ref.u, 2 * ref.v);
    cv::circle(image, p, 18, dark, 9);
    cv::circle(image, p, 18, blue, 5);
    cv::drawMarker(image, p, blue, cv::MARKER_CROSS, 16, 3);
    const cv::Point label = p + cv::Point(p.x + 80 < image.cols ? 55 : -55, p.y >= 72 ? -50 : 50);
    cv::line(image, p + (label - p) * .28, label, blue, 3);
    cv::rectangle(image, label - cv::Point(23, 20), label + cv::Point(23, 20), dark, cv::FILLED);
    cv::putText(image, "R", label + cv::Point(-9, 9), cv::FONT_HERSHEY_SIMPLEX, .8, blue, 2);
}
}  // namespace

IndexedRequest prepare_indexed_waypoint(const cv::Mat& image, const std::vector<Vec3>& cloud,
                                        const Pose6& pose, const pixel_to_world::CameraIntrinsics& cam,
                                        double range, const ParsedCommand& cmd, double offset,
                                        const cv::Mat* depth_mm) {
    if (image.empty() || image.cols < 80 || image.rows < 60 || cmd.object_name.empty() ||
        !(cam.fx > 0 && cam.fy > 0 && range > 0 && offset > 0) ||
        !std::all_of(
            pose.begin(), pose.end(), [](double x) { return std::isfinite(x); }) ||
        !std::isfinite(cam.fx + cam.fy + cam.cx + cam.cy + range + offset))
        throw std::invalid_argument("invalid RGB-D inputs");
    const bool above = cmd.nav_mode == "above", side = cmd.nav_mode == "side";
    if ((side && cmd.side != "left" && cmd.side != "right") ||
        (!side && !above && !cmd.nav_mode.empty() && cmd.nav_mode != "basic" && cmd.nav_mode != "front"))
        throw std::invalid_argument("invalid 3d navigation relation");
    const auto rotation = euler_rpy_to_matrix(pose[3], pose[4], pose[5]);
    auto unproject = [&](int u, int v, double z) {
        const Vec3 local{z, (cam.cx - u) * z / cam.fx, (cam.cy - v) * z / cam.fy};
        Vec3 world{pose[0], pose[1], pose[2]};
        for (int i = 0; i < 3; ++i)
            for (int j = 0; j < 3; ++j) world[i] += rotation[i * 3 + j] * local[j];
        return Sample{u, v, z, world};
    };
    std::vector<Sample> samples;
    Sample ref{};
    if (depth_mm) {
        if (depth_mm->type() != CV_16UC1 || depth_mm->size() != image.size())
            throw std::invalid_argument("invalid dense depth");
        std::vector<int> valid;
        valid.reserve(image.total());
        auto mm = [&](int i) { return depth_mm->at<unsigned short>(i / image.cols, i % image.cols); };
        for (int i = 0; i < image.rows * image.cols; ++i)
            if (mm(i)) valid.push_back(i);
        if (valid.empty()) throw std::runtime_error("empty depth image");
        auto rank = valid.begin() + (valid.size() - 1) * 30 / 100;
        std::nth_element(valid.begin(), rank, valid.end(), [&](int i, int j) { return mm(i) < mm(j); });
        ref = unproject(*rank % image.cols, *rank / image.cols, mm(*rank) * .001);
    } else {
        samples = project(image, cloud, pose, cam, range);
        if (samples.empty()) throw std::runtime_error("no projected depth");
        ref = samples[(samples.size() - 1) * 30 / 100];
    }
    IndexedRequest req;
    cv::resize(image, req.image, {}, 2, 2, cv::INTER_LANCZOS4);
    draw_reference(req.image, ref);
    const std::string relation = above ? "上方" : side ? (cmd.side == "left" ? "左侧" : "右侧") : "前方";
    std::string question = "前往" + cmd.object_name;
    if (cmd.distance || side || above || cmd.nav_mode == "front") {
        auto meters = number(offset, 3);
        if (meters.substr(meters.size() - 2) == ".0") meters.resize(meters.size() - 2);
        question += relation + meters + "米处";
    }
    std::ostringstream out, grammar;
    out.imbue(std::locale::classic());
    out << "首先判断「" << cmd.object_name
        << "」是否真实出现在照片中。编号不是物体名称，不证明物体存在。"
        << R"(看不到该物体时输出 {"visible":false,"waypoint":null}。看到该物体时输出 {"visible":true,"mark":"编号","waypoint":[X,Y,Z]}。)"
        << "不需要返回point_2d。只允许选择该物体表面的标记，不能用其他物体替代。\n"
        << "用户指令：" << question << "。视觉目标「" << cmd.object_name << "」。找到属于该物体的"
        << (above ? "顶边" : "可见实体") << "。图上蓝色R是独立的尺度参照，R的原图像素 [" << ref.u << ", "
        << ref.v << "]，光轴深度 " << number(ref.depth, 2, false) << "m、世界XYZ "
        << triple(ref.world, 3, ", ") << "m。"
        << "标记在物体表面，表中的三维终点已经应用指令偏移。先定位目标像素，以图像各轴 0–1000 表示。"
        << "然后在同一实体找最近的标记，从表抄终点。表按从上到下、同一行从左到右排列。\n";
    grammar << "root ::= ";
    // Map the 640x480 reference grid to the actual camera resolution.
    const double sx = image.cols / 640., sy = image.rows / 480.;
    std::array<std::vector<const Sample*>, 78> tiles;
    for (const auto& s : samples) {
        const double x = s.u / sx - 6, y = s.v / sy - 104;
        if (x >= 0 && y >= 0 && x < 13 * 49 && y < 6 * 44)
            tiles[int(y / 44) * 13 + int(x / 49)].push_back(&s);
    }
    for (int i = 0; i < 78; ++i) {
        auto& tile = tiles[i];
        const int row = i / 13, col = i % 13;
        const double x = 6 + col * 49, y = 104 + row * 44;
        // Same 10 x 9 samples per tile and 5x5 median as timber_rgbd_v2.
        std::vector<Sample> dense;
        if (depth_mm) {
            dense.reserve(90);
            for (int dy = 0; dy < 43; dy += 5)
                for (int dx = 0; dx < 47; dx += 5) {
                    int u = std::lround((x + dx) * sx), v = std::lround((y + dy) * sy);
                    if (u < 2 || v < 2 || u >= image.cols - 3 || v >= image.rows - 3) continue;
                    double d = depth_mm->at<unsigned short>(v, u) * .001;
                    if (d > .35) dense.push_back(unproject(u, v, d));
                }
            for (auto& p : dense) tile.push_back(&p);
            std::stable_sort(tile.begin(), tile.end(),
                             [](auto a, auto b) { return a->depth < b->depth; });
        }
        if (tile.size() < 7) continue;
        const double near = quantile(tile, .19), median = quantile(tile, .5);
        auto supports = [](const Sample* p, double z) {
            return std::abs(p->depth - z) < std::max(.35, .025 * z);
        };
        const auto count =
            std::count_if(tile.begin(), tile.end(), [&](auto p) { return supports(p, near); });
        const double z = median - near > .9 && count >= 3 ? near : median;
        const Sample* chosen = nullptr;
        double best = 1e9;
        for (auto p : tile) {
            if (!supports(p, z)) continue;
            const double d = std::hypot(p->u / sx - x - 21, p->v / sy - y - 19);
            if (d < best ||
                (d == best && chosen && (p->v < chosen->v || (p->v == chosen->v && p->u < chosen->u)))) {
                chosen = p;
                best = d;
            }
        }
        if (!chosen) continue;
        Sample measured = *chosen;
        if (depth_mm) {
            std::vector<unsigned short> patch;
            for (int dy = -2; dy <= 2; ++dy)
                for (int dx = -2; dx <= 2; ++dx) {
                    auto d = depth_mm->at<unsigned short>(chosen->v + dy, chosen->u + dx);
                    if (d) patch.push_back(d);
                }
            if (patch.size() < 5) continue;
            std::sort(patch.begin(), patch.end());
            measured = unproject(chosen->u, chosen->v,
                                 .0005 * (patch[(patch.size() - 1) / 2] + patch[patch.size() / 2]));
        }
        auto target = measured.world;
        if (above)
            target[2] += offset;
        else {
            target[2] = pose[2];
            if (side) {
                const double d = cmd.side == "right" ? offset : -offset;
                target[0] += d * std::sin(pose[5]);
                target[1] -= d * std::cos(pose[5]);
            } else {
                const double dx = pose[0] - target[0], dy = pose[1] - target[1];
                const double norm = std::hypot(dx, dy);
                if (norm < 1e-6) continue;
                target[0] += offset * dx / norm;
                target[1] += offset * dy / norm;
            }
        }
        const std::string mark = std::string(1, char('A' + row)) + std::to_string(col + 1);
        const int u = chosen->u, v = chosen->v;
        req.points.push_back(
            {mark, u, v, measured.world, target, {x * sx, y * sy, (x + 49) * sx, (y + 44) * sy}});
        grammar << std::quoted(answer(req.points.back())) << " | ";
        out << mark << " (" << std::lround(1000. * u / (image.cols - 1)) << ","
            << std::lround(1000. * v / (image.rows - 1)) << ") → " << triple(target, 2, ", ") << "\n";
        const cv::Scalar green(176, 255, 231);
        const cv::Point pos(2 * u, 2 * v);
        cv::circle(req.image, pos, 3, green, 2);
        const auto label = pos + cv::Point(6, 7);
        cv::putText(req.image, mark, label, cv::FONT_HERSHEY_SIMPLEX, .55, {47, 33, 23}, 4, cv::LINE_AA);
        cv::putText(req.image, mark, label, cv::FONT_HERSHEY_SIMPLEX, .55, green, 1, cv::LINE_AA);
    }
    if (req.points.empty()) throw std::runtime_error("insufficient depth support");
    grammar << std::quoted(absent) << "\n";
    out << "请先判定目标是否可见，然后仅输出上述JSON。可见时复制选中行箭头右边的XYZ，不要把箭头左边的像"
           "素当作XYZ。";
    req.prompt = out.str();
    req.grammar = grammar.str();
    return req;
}

std::optional<IndexedPoint> parse_indexed_waypoint(const IndexedRequest& request,
                                                   const std::string& reply) {
    if (reply == absent) return std::nullopt;
    for (auto p : request.points) {
        if (reply != answer(p)) continue;
        // Use the emitted (centimeter precision) XYZ, never substitute the surface.
        Json::Value root;
        Json::Reader reader;
        if (!reader.parse(reply, root)) break;
        for (int i = 0; i < 3; ++i) p.waypoint[i] = root["waypoint"][i].asDouble();
        return p;
    }
    throw std::runtime_error("reply outside indexed waypoint grammar");
}
}  // namespace diff_exec
