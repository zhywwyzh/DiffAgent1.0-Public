// Standalone ROS regression test for SensorFusion. Run against a
// private ROS master; this test publishes synthetic sensors on its own topics.
#include "diff_exec/algorithms/pixel_to_world.hpp"
#include "diff_exec/sensors/sensor_fusion.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <functional>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <nav_msgs/Odometry.h>
#include <opencv2/imgcodecs.hpp>
#include <ros/callback_queue.h>
#include <sensor_msgs/CompressedImage.h>
#include <sensor_msgs/Image.h>
#include <sensor_msgs/PointCloud2.h>
#include <sensor_msgs/point_cloud2_iterator.h>
#include <std_msgs/Bool.h>

using diff_exec::Vec3;
using diff_exec::ros1::SensorFusion;
using diff_exec::ros1::SensorFusionConfig;

void require(bool condition, const char* description) {
  if (!condition) throw std::runtime_error(description);
}

void near(double actual, double expected) {
  require(std::abs(actual - expected) < 1e-5, "point/pose differs from expected value");
}

nav_msgs::Odometry odom(double stamp, Vec3 position = {}, double yaw = 0.0) {
  nav_msgs::Odometry result;
  result.header.stamp.fromSec(stamp);
  result.header.frame_id = "world";
  result.child_frame_id = "imu";
  result.pose.pose.position.x = position[0];
  result.pose.pose.position.y = position[1];
  result.pose.pose.position.z = position[2];
  result.pose.pose.orientation.z = std::sin(yaw / 2.0);
  result.pose.pose.orientation.w = std::cos(yaw / 2.0);
  return result;
}

class Fixture {
 public:
  enum class Input { Legacy, UnityRaw, UnityCompressed };
  explicit Fixture(bool body = true, int frames = 5, int stride = 1, Input input = Input::Legacy) {
    static int next_id = 0;
    const auto prefix = "/vln_cloud_regression_" + std::to_string(++next_id);
    node.setCallbackQueue(&queue);
    config.odom_topic = prefix + "/ekf";
    config.rgb_topic = prefix + "/rgb";
    if (input == Input::UnityCompressed) config.rgb_topic += "/compressed";
    if (input != Input::Legacy) {
      config.unity_depth_topic = "/simulation/depth";
      config.point_cloud_max_range = 5.0;
    }
    config.cloud_topic_original = prefix + "/input";
    config.cloud_topic = prefix + "/output";
    config.grid_inflate_topic = prefix + "/grid";
    config.cloud_odometry_topic = body ? prefix + "/lio" : "";
    config.accumulator_frame_count = frames;
    config.accumulator_downsample_stride = stride;
    base = std::make_unique<SensorFusion>(node, config);
    cloud_pub = node.advertise<sensor_msgs::PointCloud2>(config.cloud_topic_original, 100);
    lio_pub = node.advertise<nav_msgs::Odometry>(prefix + "/lio", 1000);
    ekf_pub = node.advertise<nav_msgs::Odometry>(config.odom_topic, 100);
    rgb_pub = input == Input::UnityCompressed
        ? node.advertise<sensor_msgs::CompressedImage>(config.rgb_topic, 10)
        : node.advertise<sensor_msgs::Image>(config.rgb_topic, 10);
    if (input != Input::Legacy) {
      depth_pub = node.advertise<sensor_msgs::Image>(config.unity_depth_topic, 10);
      request_sub = node.subscribe<std_msgs::Bool>("/simulation/request_depth", 1,
          [this](const std_msgs::BoolConstPtr& request) {
            if (request->data) ++depth_requests;
          });
    }
    output_sub = node.subscribe<sensor_msgs::PointCloud2>(config.cloud_topic, 100,
        [this](const sensor_msgs::PointCloud2ConstPtr& message) {
          last = message;
          ++outputs;
        });
    until([&] {
      return cloud_pub.getNumSubscribers() && ekf_pub.getNumSubscribers() &&
          rgb_pub.getNumSubscribers() && output_sub.getNumPublishers() &&
          (!body || lio_pub.getNumSubscribers()) &&
          (input == Input::Legacy || (depth_pub.getNumSubscribers() && request_sub.getNumPublishers()));
    });
  }

  void pump(double seconds = 0.015) {
    const auto end = ros::SteadyTime::now() + ros::WallDuration(seconds);
    do { queue.callAvailable(ros::WallDuration(0.001)); }
    while (ros::SteadyTime::now() < end);
  }

  void until(const std::function<bool()>& done, double timeout = 1.5) {
    const auto end = ros::SteadyTime::now() + ros::WallDuration(timeout);
    while (!done() && ros::SteadyTime::now() < end) pump(0.002);
    require(done(), "timed out waiting for ROS callbacks/connections");
  }

  void pose(const nav_msgs::Odometry& value) { lio_pub.publish(value); pump(); }

  void cloud(double stamp, const std::vector<Vec3>& points, std::string frame = "imu") {
    sensor_msgs::PointCloud2 message;
    message.header.stamp.fromSec(stamp);
    message.header.frame_id = std::move(frame);
    sensor_msgs::PointCloud2Modifier modifier(message);
    modifier.setPointCloud2FieldsByString(1, "xyz");
    modifier.resize(points.size());
    sensor_msgs::PointCloud2Iterator<float> x(message, "x"), y(message, "y"), z(message, "z");
    for (const auto& point : points) { *x = point[0]; *y = point[1]; *z = point[2]; ++x; ++y; ++z; }
    cloud_pub.publish(message);
    pump();
  }

  void cameraPose(double stamp) {
    ekf_pub.publish(odom(stamp - 0.01, {7, 8, 9}));
    ekf_pub.publish(odom(stamp + 0.01, {7, 8, 9}));
    pump();
  }

  void rgb(double stamp, int width = 640, int height = 480) {
    sensor_msgs::Image image;
    image.header.stamp.fromSec(stamp);
    image.height = height; image.width = width; image.step = image.width * 3;
    image.encoding = config.unity_depth_topic.empty() ? "bgr8" : "rgb8";
    image.data.assign(image.height * image.step, 42);
    rgb_pub.publish(image);
    pump();
  }

  void context(double stamp) {
    cameraPose(stamp);
    rgb(stamp, 16, 12);
  }

  void depth(const sensor_msgs::Image& message) {
    depth_pub.publish(message);
    pump();
  }

  std::vector<Vec3> points() const {
    require(static_cast<bool>(last), "no output cloud");
    std::vector<Vec3> result;
    sensor_msgs::PointCloud2ConstIterator<float> x(*last, "x"), y(*last, "y"), z(*last, "z");
    for (; x != x.end(); ++x, ++y, ++z) result.push_back({*x, *y, *z});
    return result;
  }

  ros::CallbackQueue queue;
  ros::NodeHandle node;
  SensorFusionConfig config;
  std::unique_ptr<SensorFusion> base;
  ros::Publisher cloud_pub, lio_pub, ekf_pub, rgb_pub, depth_pub;
  ros::Subscriber output_sub, request_sub;
  sensor_msgs::PointCloud2ConstPtr last;
  int outputs = 0;
  int depth_requests = 0;
};

sensor_msgs::Image depthImage(double stamp, unsigned mm) {
  sensor_msgs::Image image;
  image.header.stamp.fromSec(stamp);
  image.header.frame_id = "camera_optical";
  image.width = 640; image.height = 480; image.step = 2 * image.width;
  image.encoding = "16UC1";
  image.data.resize(image.height * image.step);
  for (std::size_t i = 0; i < image.data.size(); i += 2) {
    image.data[i] = mm & 255;
    image.data[i + 1] = mm >> 8;
  }
  return image;
}

void unityDepthSync() {
  Fixture f(false, 3, 1, Fixture::Input::UnityRaw);
  f.until([&] { return f.depth_requests >= 2; });
  f.cameraPose(700);
  f.rgb(700);
  f.cloud(700, {{9, 8, 9.1}}, "world");
  require(!f.base->frameSnapshot(), "RGB/cloud pair built without requested depth");
  auto image = depthImage(700, 2000);
  ++image.header.stamp.nsec;
  f.depth(image);
  require(!f.base->frameSnapshot(), "accepted a depth stamp one nanosecond late");
  --image.header.stamp.nsec;
  image.encoding = "mono16";
  f.depth(image);
  image.encoding = "16UC1";
  image.width /= 2; image.height *= 2; image.step /= 2;
  f.depth(image);
  image.width *= 2; image.height /= 2;
  f.depth(image);
  image.step *= 2;
  image.data.pop_back();
  f.depth(image);
  require(!f.base->frameSnapshot(), "accepted malformed depth");
  f.depth(depthImage(700, 2000));
  const auto first = f.base->frameSnapshot();
  require(first && first->depth_mm && first->stamp == ros::Time(700) &&
          first->stamp == first->cloud_stamp, "depth-last did not complete the original frame");
  auto pixels = first->depth_mm->clone();
  require(pixels.type() == CV_16UC1 && pixels.at<unsigned short>(0,0) == 2000,
          "lost millimeter depth");
  pixels.setTo(0);

  f.base->withFrame([&](const diff_exec::ros1::FrameView* view) {
    require(view != nullptr, "missing pinned RGB-D frame");
    f.cameraPose(701);
    f.depth(depthImage(701, 3000));
    f.cloud(701, {{10, 8, 9.1}}, "world");
    f.rgb(701.001);
    f.rgb(701, 320, 240);
    require(f.base->frameStamp() == first->stamp, "accepted wrong RGB stamp or size");
    f.rgb(701);
    require(f.base->frameStamp() == ros::Time(701), "RGB-last matching failed");

    // A newer frame arrived while the worker held the original view.
    diff_exec::ParsedCommand command;
    command.object_name = "chair";
    command.nav_mode = "above";
    const auto request = f.base->prepareIndexedWaypoint(*view, command, 0.95);
    const auto hit = std::find_if(request.points.begin(), request.points.end(),
                                 [](const auto& p) { return p.mark == "D7"; });
    require(hit != request.points.end(), "missing dense candidate");
    near(hit->surface[0], 9);
    const auto plan = f.base->indexedPlan(*view, *hit, command);
    require(plan.depth_match_ok && plan.top.unique_points == 1, "wrong cloud for top estimate");
    for (int i = 0; i < 3; ++i) {
      near(plan.object_pose[i], hit->surface[i]);
      near(plan.target_pose[i], hit->waypoint[i]);
    }
    near(plan.target_pose[2], plan.object_pose[2] + 0.95);
  });

  f.cameraPose(702);
  f.rgb(702);
  f.depth(depthImage(702, 4000));
  f.cloud(701.999, {{11, 8, 9.1}}, "world");
  require(f.base->frameStamp() == ros::Time(701), "accepted nearby cloud stamp");
  f.cloud(702, {{11, 8, 9.1}}, "world");
  const auto last = f.base->frameSnapshot();
  require(last && last->stamp == ros::Time(702) && last->depth_mm &&
          last->depth_mm->clone().at<unsigned short>(0,0) == 4000, "cloud-last matching failed");
  require(first->depth_mm->clone().at<unsigned short>(0,0) == 2000, "depth snapshot mutated");
  f.base->withFrame([&](const diff_exec::ros1::FrameView* view) {
    diff_exec::ParsedCommand command;
    command.nav_mode = "above";
    // The surface is exactly 5 m from (7, 8, 9), even though the raised waypoint is farther.
    diff_exec::IndexedPoint hit{"D7", 320, 256, {12, 8, 9}, {12, 8, 9.95}, {300, 236, 349, 280}};
    require(last->cloud_world.size() == 3 && last->fresh_cloud_world.size() == 1,
            "expected distinct accumulated and current scans");
    const auto plan = f.base->indexedPlan(*view, hit, command);
    near(plan.raw_depth, 5.0);
    require(plan.depth_match_ok && plan.top.unique_points == 1, "indexed top at range boundary");
    near(plan.target_pose[2], 9.95);

    // All three surface coordinates contribute to range. The same tile still has top support.
    hit.surface = {11, 10, 11.25};
    hit.waypoint = {11, 10, 12.2};
    const auto above = f.base->indexedPlan(*view, hit, command);
    near(above.raw_depth, std::sqrt(4 * 4 + 2 * 2 + 2.25 * 2.25));
    require(!above.depth_match_ok && above.top.unique_points == 0, "far above estimated a top");
    near(above.target_pose[0], 11);
    near(above.target_pose[1], 10);
    near(above.target_pose[2], view->current_state[2]);
    near(above.object_pose[2], 11.25);

    command.nav_mode = "basic";
    hit.waypoint = {10.28, 9.64, 9};
    const auto basic = f.base->indexedPlan(*view, hit, command);
    require(!basic.depth_match_ok, "near waypoint confirmed a distant surface");
    near(basic.raw_depth, above.raw_depth);
    for (int i = 0; i < 3; ++i) near(basic.target_pose[i], hit.waypoint[i]);
  });
}

void unityCompressedRgb() {
  Fixture f(false, 3, 1, Fixture::Input::UnityCompressed);
  f.cameraPose(800);
  f.depth(depthImage(800, 1500));
  sensor_msgs::CompressedImage jpeg;
  jpeg.header.stamp = ros::Time(800);
  jpeg.format = "jpeg";
  cv::imencode(".jpg", cv::Mat(480, 640, CV_8UC3, cv::Scalar::all(42)), jpeg.data);
  f.rgb_pub.publish(jpeg);
  f.cloud(800, {{8.5, 8, 9.1}}, "world");
  const auto frame = f.base->frameSnapshot();
  require(frame && frame->depth_mm && frame->stamp == jpeg.header.stamp &&
          frame->stamp == frame->cloud_stamp, "compressed RGB-D synchronization failed");
}

void cloudDetection(ros::NodeHandle& node) {
  SensorFusionConfig config;
  config.color_fx = config.color_fy = 442.025;
  config.color_cx = 320;
  config.color_cy = 240;
  config.point_cloud_max_range = 5;
  SensorFusion fusion(node, config);
  diff_exec::ros1::SynchronizedSensorFrame frame;
  frame.rgb_image = diff_exec::ImmutableImage::copyOf(cv::Mat::zeros(480, 640, CV_8UC3));
  frame.current_state = frame.camera_state = {};
  using Box = std::array<double, 4>;
  const Box box{270, 190, 370, 290};
  const auto detect = [&](const Box& bbox, const std::vector<Vec3>& cloud) {
    frame.cloud_world = cloud;
    const auto plan = fusion.detectionPlan(frame, bbox, "basic", "", 1, 0, 0.8, true, false, 0, 0.7, 0);
    require(plan.has_value(), "missing bbox plan");
    return *plan;
  };

  const Vec3 center{0.65, 0, 0};
  const auto single = detect(box, {center});
  require(single.ray_hit_count == 1 && single.valid_count == 1 && single.selected_count == 1 &&
          !single.depth_match_ok && single.fallback == "insufficient_valid_pixels",
          "a single near return must not confirm depth");
  near(single.raw_depth, 0.65);

  // All round to u=364. The last point has the shortest range, but right is first along the optical axis.
  const Vec3 right{1, -0.1, 0};
  const auto same = detect(box, {{2, -0.2, 0}, right, {1.00005, -0.099, 0}});
  require(same.patch_count == 3 && same.valid_count == 1 && !same.depth_match_ok,
          "same-pixel returns counted twice");
  near(same.object_pose[0], 1);
  near(same.object_pose[1], -0.1);

  const auto pair = detect(box, {center, right});
  require(pair.depth_match_ok && pair.ray_hit_count == 2 && pair.selected_count == 2 &&
          pair.fallback == "none", "two distinct ray hits must both contribute");
  near(pair.raw_depth, (0.65 + std::sqrt(1.01)) / 2);
  near(pair.object_pose[0], 0.825);
  near(pair.object_pose[1], -0.05);

  const auto shared = detect(box, {center, {1, -0.01, 0}});
  require(shared.valid_count == 2 && shared.ray_hit_count == 1 && shared.selected_count == 2 &&
          shared.depth_match_ok && shared.fallback == "ray_hits_below_min_use_bbox_points",
          "one hit must fall back to both distinct bbox pixels");

  // Outside every cone, but closer than both hits. The two hits take priority.
  const auto hits = detect(box, {center, right, {0.4, 0.022, 0.022}});
  require(hits.valid_count == 3 && hits.ray_hit_count == 2 && hits.selected_count == 2,
          "ray selection ignored the angular footprint");
  near(hits.raw_depth, pair.raw_depth);

  const auto filtered = detect(box, {{0.05, 0, 0}, {0.1, 0, 0}, {6, 0.65, 0}, center, right});
  require(filtered.patch_count == 5 && filtered.valid_count == 2 && filtered.ray_hit_count == 2 &&
          filtered.depth_match_ok, "invalid ranges entered ray matching");
  near(filtered.overdepth_ratio, 0.2);
  near(filtered.raw_depth, pair.raw_depth);

  // At four metres the uncapped central radius exceeds 0.22 m.
  require(detect(box, {{4, 0.199, 0}}).ray_hit_count == 1 &&
          detect(box, {{4, 0.201, 0}}).ray_hit_count == 0, "0.2 m radius cap lost");

  const auto tiny = detect({318, 238, 322, 242}, {{1, 0.0018, 0.0018}, {1, -0.0018, -0.0018}});
  require(tiny.ray_hit_count == 0 && tiny.selected_count == 2 && tiny.depth_match_ok &&
          tiny.fallback == "ray_hits_below_min_use_bbox_points", "tiny bbox needs pixel fallback");
  for (const Box& flat : {Box{320, 190, 320, 290}, Box{320, 190, std::nextafter(320., 321.), 290}}) {
    const auto degenerate = detect(flat, {center, {1, 0, 0.05}});
    require(degenerate.ray_hit_count == 0 && degenerate.selected_count == 2 &&
            degenerate.depth_match_ok && degenerate.fallback == "degenerate_ray_grid_use_bbox_points",
            "collapsed grid must use the two valid bbox pixels");
  }
}

void rayGridBoundaries() {
  using namespace diff_exec::pixel_to_world;
  const CameraIntrinsics camera{100, 100, 320, 240};
  Region region;
  region.has_bbox = true;
  region.bbox = {290, 240, 350, 340};
  region.u = 320;
  region.v = 290;
  Config config;
  config.source = "cloud_only";
  config.ray_grid = 2;
  config.ray_max_distance = 0.2;
  config.ray_min_hits = 2;
  // The axis bisects the two top rays. Only the left (lower index) owns it.
  // The right ray must remain available for the second, more distant return.
  const auto result = estimate_world_candidate(
      region, {}, {{0.5, 0, 0}, {1, -0.25, 0}}, 480, 640, camera, camera, {}, config);
  require(result.ray_hit_count == 2 && result.selected_count == 2 && result.fallback == "none",
          "shared cone boundary assigned to the wrong ray");
  near(result.bearing_reference_point_world[0], 0.75);
  near(result.bearing_reference_point_world[1], -0.125);

  region.bbox = {290, -10, 350, 0};
  region.v = 0;
  const auto clipped = estimate_world_candidate(
      region, {}, {{1, 0, 2.4}, {1, -0.1, 2.4}}, 480, 640, camera, camera, {}, config);
  require(clipped.ray_hit_count == 0 && clipped.selected_count == 2 &&
          clipped.fallback == "degenerate_ray_grid_use_bbox_points", "clipped zero-height grid");
}

void depthImageSampling() {
  using namespace diff_exec::pixel_to_world;
  Region region;
  region.has_bbox = true;
  region.bbox = {0, 0, 1, 0};
  Config config;
  config.source = "depth_only";
  const CameraIntrinsics camera{100, 100, 0, 0};
  const auto result = estimate_world_candidate(
      region, {1, 2, {1, 2}}, {}, 1, 2, camera, camera, {}, config);
  near(result.raw_depth, 1);
}

void accumulatedPixel() {
  Fixture f(false, 5);
  for (int i = 1; i <= 5; ++i) {
    const double stamp = 900 + i * 0.1;
    f.cameraPose(stamp);
    f.rgb(stamp);
    f.cloud(stamp, {{7.65, 8, 9.1}}, "world");
    if (i != 3 && i != 5) continue;
    const auto frame = f.base->frameSnapshot();
    require(frame && frame->cloud_world.size() == static_cast<std::size_t>(i), "missing accumulated scans");
    const auto plan = f.base->detectionPlan(
        *frame, {278, 200, 378, 300}, "basic", "", 1, 0, 0.8, true, false, 0, 0.7, 0);
    require(plan && plan->patch_count == i && plan->valid_count == 1 && plan->ray_hit_count == 1 &&
            plan->selected_count == 1 && !plan->depth_match_ok, "repeated scans confirmed a single pixel");
  }
}

void legacyWorld() {
  Fixture f(false, 3, 2);
  const double nan = std::numeric_limits<double>::quiet_NaN();
  for (int i = 0; i < 4; ++i) {
    f.context(100 + i * 0.1);
    f.cloud(100 + i * 0.1, {{double(i), 2, 3}, {nan, 0, 0}, {80, 0, 0}, {double(i+10), 4, 5}}, "world");
    f.until([&] { return f.outputs == i + 1; });
  }
  const auto points = f.points();
  require(points.size() == 6, "legacy three-frame/stride-two behavior changed");
  near(points.front()[0], 1); near(points[1][0], 11); near(points.back()[0], 13);
  const auto frame = f.base->frameSnapshot();
  require(frame.has_value(), "legacy RGB/EKF synchronization changed");
  near(frame->cloud_world.front()[2], 2.9);
  near(frame->current_state[0], 7); near(frame->camera_state[2], 9);
  near(f.last->header.stamp.toSec(), 100.3);
  f.context(101);
  f.cloud(101.01, {{1, 2, 3}}, "world");
  const auto approximate = f.base->frameSnapshot();
  require(approximate && !approximate->depth_mm && approximate->stamp == ros::Time(101) &&
          approximate->stamp != approximate->cloud_stamp, "legacy approximate synchronization changed");
}

void transformsAndSnapshots() {
  Fixture f;
  f.context(200);
  f.cloud(200, {{1, 0, 2}, {2, 0, 3}});
  require(f.outputs == 0, "body cloud accepted without timestamp-matched LIO");
  f.pose(odom(200, {10, 20, 30}, std::acos(-1.0) / 2));
  f.until([&] { return f.outputs == 1; });
  auto points = f.points();
  require(points.size() == 2 && f.last->header.frame_id == "world", "dense/world output changed");
  near(points[0][0], 10); near(points[0][1], 21); near(points[0][2], 32);
  auto snapshot = f.base->frameSnapshot();
  require(snapshot.has_value(), "body cloud did not produce sensor frame");
  near(snapshot->cloud_world[0][2], 31.9);
  near(snapshot->current_state[0], 7); // LIO must not replace the existing EKF camera pose.
  f.cloud(200, {{99, 0, 0}});
  f.cloud(199.9, {{99, 0, 0}});
  require(f.outputs == 1, "duplicate/old body cloud accumulated twice");
  f.pump(2.3);
  require(!f.base->frameSnapshot(), "idle timer failed to clear stale sensor frame");
  require(snapshot->cloud_world.size() == 2 && snapshot->rgb_image.at<unsigned char>(0,0) == 42,
          "cache cleanup invalidated an owned inference snapshot");
  f.pose(odom(200.1)); f.cloud(200.1, {{4, 0, 0}});
  f.until([&] { return f.outputs == 2; });
  require(f.points().size() == 1, "idle recovery reused expired accumulated scans");
}

void interpolationAndRejection() {
  Fixture f;
  f.pose(odom(300, {}, 0));
  f.cloud(300.1, {{1, 0, 0}});
  require(f.outputs == 0, "latest pose extrapolated into future cloud");
  f.pose(odom(300.2, {2, 0, 0}, std::acos(-1.0)));
  f.until([&] { return f.outputs == 1; });
  near(f.points()[0][0], 1); near(f.points()[0][1], 1);
  f.pose(odom(301)); f.pose(odom(301.4)); f.cloud(301.2, {{1, 0, 0}});
  require(f.outputs == 1, "large odometry gap was interpolated");
  auto invalid = odom(301.2);
  invalid.header.frame_id = "map"; f.pose(invalid);
  invalid = odom(301.2); invalid.child_frame_id = "lidar"; f.pose(invalid);
  invalid = odom(301.2); invalid.pose.pose.orientation.w = 0; f.pose(invalid);
  require(f.outputs == 1, "invalid pose/frame accepted");
  f.pose(odom(301.2, {3, 0, 0}));
  f.until([&] { return f.outputs == 2; });
  near(f.points().back()[0], 4);
  f.cloud(302, {{9, 0, 0}}); // Unmatched older scan must not block 302.1.
  f.pose(odom(302.1)); f.cloud(302.1, {{5, 0, 0}});
  f.until([&] { return f.outputs == 3; });
  f.pose(odom(302)); require(f.outputs == 3, "late old scan entered accumulation");
}

void perFrameMotionAndBounds() {
  Fixture f;
  for (int i = 0; i < 7; ++i) {
    f.pose(odom(400 + i * 0.1, {double(i), 0, 0}));
    f.cloud(400 + i * 0.1, {{10.0-i, 0, 0}});
    f.until([&] { return f.outputs == i + 1; });
    require(f.points().size() == static_cast<std::size_t>(std::min(i+1, 5)), "frame count unbounded");
    for (const auto& p : f.points()) near(p[0], 10);
  }
  f.pose(odom(403)); f.cloud(403, {{1, 0, 0}});
  f.until([&] { return f.outputs == 8; });
  require(f.points().size() == 1, "scan timestamp horizon did not prune old frames");
}

void pendingBoundsAndExpiry() {
  Fixture f;
  for (int i = 0; i < 21; ++i) f.cloud(500 + i * 0.01, {{double(i), 0, 0}});
  f.pose(odom(500)); require(f.outputs == 0, "pending queue exceeded 20 clouds");
  f.pose(odom(500.01)); f.until([&] { return f.outputs == 1; });
  f.pump(2.3);
  f.pose(odom(500.2)); require(f.outputs == 1, "expired pending cloud was revived");
}

void odometryBoundsAndExpiry() {
  Fixture f;
  for (int i = 0; i < 501; ++i) {
    f.lio_pub.publish(odom(600 + i * 0.001)); f.pump(0.001);
  }
  f.pump(0.1);
  f.cloud(600, {{1, 0, 0}});
  require(f.outputs == 0, "odometry count exceeded 500");
  f.cloud(600.001, {{2, 0, 0}});
  f.until([&] { return f.outputs == 1; });
  f.pose(odom(610)); // Prunes 600.x by sensor time, independently of arrival age.
  f.cloud(600.5, {{3, 0, 0}}); require(f.outputs == 1, "odometry timestamp horizon exceeded five seconds");
  f.pump(5.3);
  f.cloud(610, {{4, 0, 0}});
  require(f.outputs == 1, "idle timer retained odometry beyond five seconds");
  f.pose(odom(610)); f.until([&] { return f.outputs == 2; });
  near(f.points()[0][0], 4);
}

int main(int argc, char** argv) {
  ros::init(argc, argv, "vln_cloud_input_regression", ros::init_options::AnonymousName);
  // Keep the ROS transport alive across fixtures with independent callback queues.
  ros::NodeHandle node;
  try {
    cloudDetection(node); std::cout << "PASS adaptive cloud rays, valid pixels, sampling, fallback and radius cap\n";
    rayGridBoundaries(); std::cout << "PASS unique cone boundary ownership and clipped grid fallback\n";
    depthImageSampling(); std::cout << "PASS depth image keeps single-sample minimum\n";
    accumulatedPixel(); std::cout << "PASS same-pixel deduplication across 3 and 5 scans\n";
    legacyWorld(); std::cout << "PASS legacy world input, sampling, RGB/EKF and z offset\n";
    unityDepthSync(); std::cout << "PASS exact Unity RGB-D/cloud sync, requests and pinned indexed plan\n";
    unityCompressedRgb(); std::cout << "PASS compressed Unity RGB-D/cloud sync\n";
    transformsAndSnapshots(); std::cout << "PASS exact body transform, duplicate rejection, idle cleanup and snapshot ownership\n";
    interpolationAndRejection(); std::cout << "PASS interpolation, frame validation, missing/late odometry\n";
    perFrameMotionAndBounds(); std::cout << "PASS per-frame motion compensation and bounded accumulation\n";
    pendingBoundsAndExpiry(); std::cout << "PASS pending count and timeout\n";
    odometryBoundsAndExpiry(); std::cout << "PASS odometry count and five-second expiry\n";
  } catch (const std::exception& error) {
    std::cerr << "FAIL: " << error.what() << '\n';
    return 1;
  }
  return 0;
}
