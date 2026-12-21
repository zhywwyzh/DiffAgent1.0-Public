#include "diff_vln/vln_fsm/state_machine.hpp"

#include <algorithm>
#include <iomanip>
#include <sstream>

#include <cv_bridge/cv_bridge.h>
#include <opencv2/imgproc.hpp>
#include <std_msgs/Int32.h>

namespace diff_vln::ros1 {

class RosImageEncoder final {
 public:
  static void publish(const ImmutableImage& image, ros::Publisher& publisher) {
    publish(image.pixels_, publisher);
  }

  static void publish(const cv::Mat& image, ros::Publisher& publisher) {
    if (image.empty()) return;
    cv_bridge::CvImage output;
    output.header.stamp = ros::Time::now();
    output.header.frame_id = "world";
    output.encoding = "bgr8";
    output.image = image;
    publisher.publish(output.toImageMsg());
  }
};

namespace {

std::string jsonEscape(const std::string& value) {
  std::ostringstream output;
  for (unsigned char character : value) {
    switch (character) {
      case '\\': output << "\\\\"; break;
      case '"': output << "\\\""; break;
      case '\b': output << "\\b"; break;
      case '\f': output << "\\f"; break;
      case '\n': output << "\\n"; break;
      case '\r': output << "\\r"; break;
      case '\t': output << "\\t"; break;
      default:
        if (character < 0x20) {
          static constexpr char digits[] = "0123456789abcdef";
          output << "\\u00" << digits[character >> 4] << digits[character & 0x0f];
        } else {
          output << static_cast<char>(character);
        }
    }
  }
  return output.str();
}

}  // namespace

int DiffVlnFsm::legacyVlnState(MonitorUpdate update) const {
  switch (update) {
    case MonitorUpdate::Init: return kVlnStateInit;
    case MonitorUpdate::WaitMission: return kVlnStateWaitForMission;
    case MonitorUpdate::Plan: return kVlnStatePlan;
    case MonitorUpdate::Publish: return kVlnStatePublish;
    case MonitorUpdate::WaitActionFinish: return kVlnStateWaitActionFinish;
    case MonitorUpdate::EgoFinish: return kVlnStateEgoFinish;
    case MonitorUpdate::Keep: break;
  }
  return vln_state_;
}

void DiffVlnFsm::monitorCallback(const ros::TimerEvent&) {
  std::optional<std::string> command_raw;
  int state = 0;
  int status = 0;
  bool action = false;
  bool planning = false;
  std::string outcome;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (!commands_.empty()) command_raw = commands_.front().raw;
    state = vln_state_;
    status = command_status_;
    action = action_.has_value() || pending_completion_.has_value();
    planning = planning_;
    outcome = task_outcome_;
  }
  std_msgs::Int32 integer;
  integer.data = command_type_;
  command_type_publisher_.publish(integer);
  integer.data = state;
  vln_state_publisher_.publish(integer);
  std_msgs::String outcome_message;
  outcome_message.data = outcome;
  task_outcome_publisher_.publish(outcome_message);
  integer.data = status;
  command_status_publisher_.publish(integer);
  std_msgs::Bool boolean;
  boolean.data = status == kCommandStatusMissionDone ||
      status == kCommandStatusAdvanceReady;
  finish_mission_publisher_.publish(boolean);
  boolean.data = status == kCommandStatusAdvanceReady;
  finish_command_publisher_.publish(boolean);
  boolean.data = action;
  action_in_progress_publisher_.publish(boolean);
  boolean.data = planning;
  if_plan_publisher_.publish(boolean);
  std_msgs::String content;
  std::ostringstream json;
  json << '[';
  // command_content in the Python runtime contained only the prompt that
  // was currently being executed; remaining prompts stayed in prepare_content.
  if (command_raw) {
    json << '"' << jsonEscape(*command_raw) << '"';
  }
  json << ']';
  content.data = json.str();
  command_content_publisher_.publish(content);
}

void DiffVlnFsm::publishNavigationProgress(const std::string& text) {
  if (text.empty()) return;
  std_msgs::String message;
  message.data = text;
  navigation_progress_publisher_.publish(message);
}

void DiffVlnFsm::publishPointCloudDebug(
    const diff_vln::ros1::DetectionNavigationPlan& plan) {
  if (point_cloud_debug_publisher_.getNumSubscribers() == 0) return;
  const int ray_total = std::max(
      1, config_.base.ray_grid * config_.base.ray_grid);
  std::ostringstream output;
  output << "[调试][点云] patch_count=" << plan.patch_count
         << ", valid_count=" << plan.valid_count
         << ", overdepth_ratio=" << std::fixed << std::setprecision(3)
         << plan.overdepth_ratio
         << " (threshold<=" << config_.base.maximum_overdepth << ")"
         << ", ray_hit_count=" << plan.ray_hit_count << "/" << ray_total
         << " (min=" << config_.base.ray_min_hits << ")"
         << ", selected_count=" << plan.selected_count
         << ", raw_depth=" << std::setprecision(2) << plan.raw_depth << "m"
         << ", depth_match_ok="
         << (plan.depth_match_ok ? "true" : "false")
         << ", fallback=" << plan.fallback;
  std_msgs::String message;
  message.data = output.str();
  point_cloud_debug_publisher_.publish(message);
}

void DiffVlnFsm::publishPointCloudDebugFailure(const std::string& fallback) {
  if (point_cloud_debug_publisher_.getNumSubscribers() == 0) return;
  std_msgs::String message;
  message.data =
      "[调试][点云] patch_count=unavailable, valid_count=unavailable, "
      "overdepth_ratio=unavailable, ray_hit_count=unavailable, "
      "selected_count=unavailable, depth_match_ok=false, fallback=" + fallback;
  point_cloud_debug_publisher_.publish(message);
}

void DiffVlnFsm::publishMissionImages(const ImmutableImage& image) {
  if (image.empty()) return;
  if (first_mission_image_.empty()) first_mission_image_ = image.clone();
  if (first_image_publisher_.getNumSubscribers() > 0)
    RosImageEncoder::publish(first_mission_image_, first_image_publisher_);
  if (current_image_publisher_.getNumSubscribers() > 0)
    RosImageEncoder::publish(image, current_image_publisher_);
}

void DiffVlnFsm::publishIndexedImage(const cv::Mat& marked) {
  if (navigation_image_publisher_.getNumSubscribers() > 0)
    RosImageEncoder::publish(marked, navigation_image_publisher_);
}

void DiffVlnFsm::publishNavigationImage(
    const ImmutableImage& image,
    const std::array<double, 4>& bbox) {
  if (image.empty() || navigation_image_publisher_.getNumSubscribers() == 0) return;
  cv::Mat annotated = image.clone();
  cv::rectangle(
      annotated,
      cv::Point(static_cast<int>(bbox[0]), static_cast<int>(bbox[1])),
      cv::Point(static_cast<int>(bbox[2]), static_cast<int>(bbox[3])),
      cv::Scalar(0, 255, 255), 3);
  RosImageEncoder::publish(annotated, navigation_image_publisher_);
}

}  // namespace diff_vln::ros1
