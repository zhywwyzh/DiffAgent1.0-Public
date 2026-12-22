#include "diff_exec/algorithms/object_top_estimation.hpp"
#include "diff_exec/algorithms/camera_geometry.hpp"

#include <algorithm>
#include <cmath>
#include <map>
#include <limits>
#include <numeric>
#include <queue>
#include <random>
#include <tuple>

namespace diff_exec {
namespace {
using Key = std::tuple<int, int, int>;
struct Sample { Vec3 p; double depth, u, v; bool original = false; };
Key cell(const Vec3& p, double size) {
    return {static_cast<int>(std::floor(p[0] / size)),
            static_cast<int>(std::floor(p[1] / size)),
            static_cast<int>(std::floor(p[2] / size))};
}
double squared_distance(const Vec3& a, const Vec3& b) {
    double sum = 0;
    for (int k = 0; k < 3; ++k) sum += (a[k] - b[k]) * (a[k] - b[k]);
    return sum;
}
double median(std::vector<double> v) {
    std::sort(v.begin(), v.end());
    return v[v.size() / 2];
}

// Fit z=a*x+b*y+c. Near-horizontal surfaces only; vertical sides cannot
// determine an unseen top. Partial support never extends an infinite plane.
bool solve_plane(const std::vector<Vec3>& points, std::array<double, 3>& out) {
    double m[3][4]{};
    for (const auto& p : points) {
        const double r[3] = {p[0], p[1], 1.0};
        for (int i = 0; i < 3; ++i) {
            for (int j = 0; j < 3; ++j) m[i][j] += r[i] * r[j];
            m[i][3] += r[i] * p[2];
        }
    }
    for (int i = 0; i < 3; ++i) {
        int pivot = i;
        for (int j = i + 1; j < 3; ++j)
            if (std::abs(m[j][i]) > std::abs(m[pivot][i])) pivot = j;
        if (std::abs(m[pivot][i]) < 1e-9) return false;
        for (int k = i; k < 4; ++k) std::swap(m[i][k], m[pivot][k]);
        const double divisor = m[i][i];
        for (int k = i; k < 4; ++k) m[i][k] /= divisor;
        for (int j = 0; j < 3; ++j) if (j != i) {
            const double scale = m[j][i];
            for (int k = i; k < 4; ++k) m[j][k] -= scale * m[i][k];
        }
    }
    out = {m[0][3], m[1][3], m[2][3]};
    return std::hypot(out[0], out[1]) <= 0.58;  // ~30 degrees from horizontal.
}
void refine_top_plane(const std::vector<Sample>& target, TopEstimate& result) {
    std::vector<Vec3> band;
    for (const auto& s : target)
        if (s.p[2] >= result.position[2] - 0.12 && s.p[2] <= result.position[2] + 0.03)
            band.push_back(s.p);
    if (band.size() < 8) return;
    std::mt19937 random(0);
    std::vector<Vec3> best;
    for (int iteration = 0; iteration < 64; ++iteration) {
        std::vector<Vec3> seed;
        for (int i = 0; i < 3; ++i) seed.push_back(band[random() % band.size()]);
        std::array<double, 3> plane;
        if (!solve_plane(seed, plane)) continue;
        std::vector<Vec3> inliers;
        for (const auto& p : band)
            if (std::abs(p[2] - plane[0]*p[0] - plane[1]*p[1] - plane[2]) <= 0.03)
                inliers.push_back(p);
        if (inliers.size() > best.size()) best = std::move(inliers);
    }
    if (best.size() < 8 || best.size() < 0.65 * band.size()) return;
    std::array<double, 3> plane;
    if (!solve_plane(best, plane)) return;
    Vec3 center{};
    double residual = 0;
    for (const auto& p : best) {
        for (int k = 0; k < 3; ++k) center[k] += p[k] / best.size();
        const double error = p[2] - plane[0]*p[0] - plane[1]*p[1] - plane[2];
        residual += error * error;
    }
    // The center is a convex combination of observed top support. A seat plane
    // can never lower an already supported higher chair-back boundary.
    result.position[0] = center[0];
    result.position[1] = center[1];
    result.position[2] = std::max(result.position[2], plane[0]*center[0] + plane[1]*center[1] + plane[2]);
    result.plane_fitted = true;
    result.plane_residual = std::sqrt(residual / best.size());
}
}  // namespace

bool valid_top_estimation_config(const TopEstimationConfig& c) {
    for (double v : {c.voxel_size,c.cluster_radius,c.depth_band,c.support_radius,c.upper_fraction})
        if (!std::isfinite(v) || v <= 0) return false;
    return c.voxel_size >= 0.01 && c.voxel_size <= 0.2 &&
           c.cluster_radius >= c.voxel_size && c.cluster_radius <= 0.5 &&
           c.depth_band <= 2 && c.support_radius >= c.voxel_size && c.support_radius <= 0.5 &&
           c.upper_fraction <= 0.4 && c.min_points >= 6 && c.min_points <= 1000 &&
           c.min_top_points >= 3 && c.min_top_points <= c.min_points &&
           std::isfinite(c.bbox_expand_ratio) && c.bbox_expand_ratio >= 0 && c.bbox_expand_ratio <= .25 &&
           std::isfinite(c.bbox_expand_max_m) && c.bbox_expand_max_m >= c.voxel_size && c.bbox_expand_max_m <= .5;
}

TopEstimate estimate_object_top(
    const std::vector<Vec3>& cloud, const std::array<double, 4>& bbox,
    int image_width, int image_height, const pixel_to_world::CameraIntrinsics& camera,
    const Pose6& pose, double max_range, const TopEstimationConfig& config) {
    TopEstimate result;
    if (cloud.empty()) { result.reason = "fresh_cloud_missing"; return result; }
    if (!std::all_of(bbox.begin(), bbox.end(), [](double v) { return std::isfinite(v); }) ||
        image_width <= 0 || image_height <= 0 || bbox[2] <= bbox[0] || bbox[3] <= bbox[1] ||
        !std::isfinite(camera.fx) || !std::isfinite(camera.fy) || camera.fx <= 0 || camera.fy <= 0 ||
        !std::isfinite(camera.cx) || !std::isfinite(camera.cy) ||
        !std::all_of(pose.begin(),pose.end(),[](double v){return std::isfinite(v);}) ||
        !std::isfinite(max_range) || max_range <= 0 || !valid_top_estimation_config(config)) {
        result.reason = "invalid_top_input"; return result;
    }
    if (bbox[1] <= 2.0) { result.reason = "image_top_truncated"; return result; }
    const double pad_x = config.bbox_expand_ratio * (bbox[2]-bbox[0]);
    const double pad_y = config.bbox_expand_ratio * (bbox[3]-bbox[1]);
    const std::array<double,4> roi{
        std::max(0.0,bbox[0]-pad_x), std::max(0.0,bbox[1]-pad_y),
        std::min(image_width-1.0,bbox[2]+pad_x), std::min(image_height-1.0,bbox[3]+pad_y)};
    const auto rotation = euler_rpy_to_matrix(pose[3], pose[4], pose[5]);
    std::map<Key, Sample> voxels;
    std::map<Key, Sample> boundary_context;
    for (const auto& p : cloud) {
        if (!std::all_of(p.begin(), p.end(), [](double v) { return std::isfinite(v) && std::abs(v) < 1e5; })) continue;
        Vec3 local{};
        for (int i = 0; i < 3; ++i)
            for (int j = 0; j < 3; ++j) local[i] += rotation[j*3+i] * (p[j] - pose[j]);
        if (local[0] <= 0.1 || squared_distance(p, {pose[0],pose[1],pose[2]}) > max_range*max_range) continue;
        const double u = camera.cx - camera.fx * local[1] / local[0];
        const double v = camera.cy - camera.fy * local[2] / local[0];
        const bool outside = u < roi[0] || u > roi[2] || v < roi[1];
        if (outside) {
            if (u >= std::max(0.0,roi[0]-std::max(6.0,.15*(bbox[2]-bbox[0]))) &&
                u <= std::min(image_width-1.0,roi[2]+std::max(6.0,.15*(bbox[2]-bbox[0]))) &&
                v >= std::max(0.0,roi[1]-std::max(6.0,.15*(bbox[3]-bbox[1]))) && v <= roi[3] &&
                boundary_context.size() < 16000)
                boundary_context[cell(p,config.voxel_size)] = {p,local[0],u,v};
            continue;
        }
        if (v > roi[3]) continue;
        const bool original = u >= bbox[0] && u <= bbox[2] && v >= bbox[1] && v <= bbox[3];
        auto key = cell(p, config.voxel_size);
        auto found = voxels.find(key);
        if (found == voxels.end() || p[2] > found->second.p[2]) voxels[key] = {p,local[0],u,v,original};
        if (voxels.size() > 16000) { result.reason = "top_cloud_too_large"; return result; }
    }
    result.unique_points = static_cast<int>(voxels.size());
    if (result.unique_points < config.min_points) { result.reason = "too_few_unique_points"; return result; }
    std::vector<Sample> points;
    std::map<Key,std::vector<int>> buckets;
    for (const auto& entry : voxels) {
        buckets[cell(entry.second.p,config.cluster_radius)].push_back(static_cast<int>(points.size()));
        points.push_back(entry.second);
    }
    std::vector<bool> used(points.size());
    std::vector<std::vector<int>> clusters;
    const double radius_squared = config.cluster_radius*config.cluster_radius;
    for (int seed = 0; seed < static_cast<int>(points.size()); ++seed) {
        if (used[seed] || !points[seed].original) continue;
        std::queue<int> queue; queue.push(seed); used[seed] = true;
        std::vector<int> cluster;
        while (!queue.empty()) {
            const int index = queue.front(); queue.pop(); cluster.push_back(index);
            const auto [x,y,z] = cell(points[index].p,config.cluster_radius);
            for (int dx=-1;dx<=1;++dx) for(int dy=-1;dy<=1;++dy) for(int dz=-1;dz<=1;++dz) {
                auto entry = buckets.find({x+dx,y+dy,z+dz});
                if (entry == buckets.end()) continue;
                for (int other : entry->second)
                    if (points[other].original && !used[other] &&
                        squared_distance(points[index].p,points[other].p) <= radius_squared) {
                        used[other] = true; queue.push(other);
                    }
            }
        }
        if (cluster.size() >= static_cast<std::size_t>(config.min_top_points)) clusters.push_back(std::move(cluster));
    }
    // Require a substantial foreground component. A nearer singleton cannot
    // select the depth layer, and a dense distant wall cannot win by size alone.
    double foreground = std::numeric_limits<double>::infinity();
    for (const auto& cluster : clusters) {
        std::vector<double> depths;
        for (int index : cluster) if (points[index].original) depths.push_back(points[index].depth);
        if (depths.size() < static_cast<std::size_t>(std::max(6,config.min_points/2))) continue;
        foreground = std::min(foreground,median(std::move(depths)));
    }
    if (!std::isfinite(foreground)) { result.reason = "foreground_unresolved"; return result; }
    // Only original-box foreground points may seed growth. Expanded pixels
    // cannot replace the target with a larger/nearer background component.
    std::vector<int> seeds;
    for (const auto& cluster : clusters) {
        std::vector<double> depths;
        for (int index : cluster) if (points[index].original) depths.push_back(points[index].depth);
        if (depths.size() < static_cast<std::size_t>(config.min_top_points)) continue;
        if (std::abs(median(std::move(depths))-foreground) > config.depth_band) continue;
        for (int index : cluster)
            if (points[index].original && std::abs(points[index].depth-foreground) <= config.depth_band)
                seeds.push_back(index);
    }
    std::vector<bool> allowed(points.size()), selected(points.size());
    std::map<Key,std::vector<int>> seed_buckets;
    std::queue<int> growth;
    for (int i : seeds) {
        allowed[i]=selected[i]=true; growth.push(i);
        seed_buckets[cell(points[i].p,config.bbox_expand_max_m)].push_back(i);
    }
    for (int i=0;i<static_cast<int>(points.size());++i) {
        if (points[i].original || std::abs(points[i].depth-foreground) > config.depth_band) continue;
        const auto [x,y,z] = cell(points[i].p,config.bbox_expand_max_m);
        for (int dx=-1;dx<=1 && !allowed[i];++dx)
            for (int dy=-1;dy<=1 && !allowed[i];++dy)
                for (int dz=-1;dz<=1 && !allowed[i];++dz) {
                    auto entry=seed_buckets.find({x+dx,y+dy,z+dz});
                    if(entry==seed_buckets.end()) continue;
                    for(int seed:entry->second)
                        if(squared_distance(points[i].p,points[seed].p) <=
                           config.bbox_expand_max_m*config.bbox_expand_max_m) { allowed[i]=true;break; }
                }
    }
    // Flood through depth-consistent neighbors; disconnected pixels at the
    // same depth are not enough. The metric cap is always relative to seeds.
    while(!growth.empty()) {
        const int i=growth.front();growth.pop();
        const auto [x,y,z]=cell(points[i].p,config.cluster_radius);
        for(int dx=-1;dx<=1;++dx) for(int dy=-1;dy<=1;++dy) for(int dz=-1;dz<=1;++dz) {
            auto entry=buckets.find({x+dx,y+dy,z+dz});
            if(entry==buckets.end()) continue;
            for(int j:entry->second) if(allowed[j]&&!selected[j]&&squared_distance(points[i].p,points[j].p)<=radius_squared) {
                selected[j]=true;growth.push(j);
            }
        }
    }
    std::vector<Sample> target;
    for(int i=0;i<static_cast<int>(points.size());++i) if(selected[i]) {
        target.push_back(points[i]); if(!points[i].original) ++result.expanded_points;
    }
    result.target_points = static_cast<int>(target.size());
    if (result.target_points < config.min_points) { result.reason = "target_cluster_too_small"; return result; }
    // Padding must not move the required evidence band away from the original
    // object's upper region (which would reject a slightly loose valid box).
    const double upper_limit = bbox[1] + std::max(6.0,config.upper_fraction*(bbox[3]-bbox[1]));
    for (const auto& s : target) if (s.v <= upper_limit) ++result.upper_points;
    if (result.upper_points < config.min_top_points) { result.reason = "upper_boundary_unsupported"; return result; }
    std::sort(target.begin(),target.end(),[](const Sample& a,const Sample& b){ return a.p[2] > b.p[2]; });
    bool found = false;
    for (const auto& candidate : target) {
        int support = 0;
        for (const auto& s : target)
            if (std::abs(candidate.p[2]-s.p[2]) <= 1.5*config.voxel_size &&
                squared_distance(candidate.p,s.p) <= config.support_radius*config.support_radius) ++support;
        if (support < config.min_top_points) continue;
        result.position = candidate.p;
        result.support_points = support;
        found = true; break;
    }
    if (!found) { result.reason = "top_support_missing"; return result; }
    const double image_edge_margin=std::max(2.0,std::min(8.0,.05*(bbox[3]-bbox[1])));
    int image_edge_support=0;
    for(const auto& s:target) if(roi[1]<=image_edge_margin && s.v<=image_edge_margin) ++image_edge_support;
    if(image_edge_support>=config.min_top_points) { result.reason="image_top_truncated";return result; }
    int continuation = 0;
    for (const auto& entry : boundary_context) {
        const auto& s = entry.second;
        if (std::abs(s.depth-foreground) > config.depth_band || s.p[2] < result.position[2]-.03) continue;
        for (const auto& t : target)
            if (t.v <= upper_limit && squared_distance(t.p,s.p) <= radius_squared) {
                ++continuation; break;
            }
        if (continuation >= config.min_top_points) {
            result.reason = "upper_boundary_continues_outside_expansion"; return result;
        }
    }
    int metric_continuation=0;
    for(int i=0;i<static_cast<int>(points.size());++i) {
        const auto& s=points[i];
        if(selected[i] || s.p[2] <= result.position[2]+.5*config.voxel_size ||
           std::abs(s.depth-foreground)>config.depth_band) continue;
        for(const auto& t:target) if(squared_distance(t.p,s.p)<=radius_squared) {
            ++metric_continuation;break;
        }
        if(metric_continuation>=config.min_top_points) {
            result.reason="upper_boundary_exceeds_metric_growth";return result;
        }
    }
    // Use the center of observed upper support as XY, not an isolated tip's XY.
    double x=0,y=0; int count=0;
    for (const auto& s : target) if (s.p[2] >= result.position[2]-0.12 && s.p[2] <= result.position[2]) {
        x+=s.p[0]; y+=s.p[1]; ++count;
    }
    result.position[0]=x/count; result.position[1]=y/count;
    refine_top_plane(target,result);
    result.valid = true; result.reason = "ok";
    return result;
}
}  // namespace diff_exec
