#pragma once

#include "diff_exec/types/immutable_image.hpp"

#include <array>
#include <functional>
#include <mutex>
#include <optional>
#include <string>

#include <opencv2/core/mat.hpp>

namespace diff_exec {

struct NativeVlmObservation {
    bool request_ok = false;
    bool visible = false;
    bool finish_mission = false;
    std::optional<std::array<double, 4>> bbox;
    std::string raw_response;
};

struct NativeVlmAnswer {
    bool request_ok = false;
    std::string answer;
    std::string error;
};

class VlmClient final {
 public:
    explicit VlmClient(
        std::string base_url = "http://127.0.0.1:2230/v1",
        double timeout_seconds = 5.0);

    NativeVlmObservation search_and_locate(
        const cv::Mat& image,
        const std::string& target);

    // Explicit override for deployments that need legacy two-stage grounding.
    NativeVlmObservation search_and_locate(
        const cv::Mat& image,
        const std::string& target,
        const std::string& grounding_mode);

    NativeVlmObservation search_and_locate(
        const ImmutableImage& image,
        const std::string& target);

    NativeVlmObservation search_and_locate(
        const ImmutableImage& image,
        const std::string& target,
        const std::string& grounding_mode);

    std::string invoke_indexed(
        const cv::Mat& marked, const std::string& prompt, const std::string& grammar);

    NativeVlmAnswer answer_question(
        const cv::Mat& image,
        const std::string& question,
        double total_timeout_seconds = 30.0,
        const std::function<void(const std::string&)>& on_delta = {});

    NativeVlmObservation warmup(
        const cv::Mat& image,
        const std::string& target,
        double total_timeout_seconds);

    NativeVlmObservation warmup(
        const ImmutableImage& image,
        const std::string& target,
        double total_timeout_seconds);

 private:
    NativeVlmObservation search_two_stage(
        const cv::Mat& image, const std::string& target);
    std::string invoke(
        const std::string& image_url,
        const std::string& prompt,
        double total_timeout_seconds = 0.0,
        int max_tokens = 256,
        const std::function<void(const std::string&)>& on_delta = {},
        bool single_stage_grounding = false,
        bool cache_prompt = false,
        const std::string& grammar = {});
    NativeVlmObservation check_visibility_encoded(
        const std::string& image_url,
        const std::string& target,
        double total_timeout_seconds,
        bool cache_prompt = false);
    NativeVlmObservation check_visibility_impl(
        const cv::Mat& image,
        const std::string& target,
        double total_timeout_seconds);
    std::string resolve_model(double total_timeout_seconds = 0.0);

    std::string base_url_;
    double timeout_seconds_;
    std::mutex lock_;
};

}  // namespace diff_exec
