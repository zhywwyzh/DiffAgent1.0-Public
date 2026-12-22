#include "diff_exec/inference/vlm_client.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <exception>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include <curl/curl.h>
#include <json/json.h>
#include <opencv2/imgcodecs.hpp>
#include <opencv2/imgproc.hpp>

namespace diff_exec {
namespace {

struct CurlHandle final {
    CURL* value = curl_easy_init();
    ~CurlHandle() {
        if (value != nullptr) curl_easy_cleanup(value);
    }
};

struct CurlHeaders final {
    curl_slist* value = nullptr;
    ~CurlHeaders() { curl_slist_free_all(value); }
};

std::string trim(const std::string& input) {
    const auto first = input.find_first_not_of(" \t\r\n\f\v");
    if (first == std::string::npos) return {};
    const auto last = input.find_last_not_of(" \t\r\n\f\v");
    return input.substr(first, last - first + 1);
}

std::string ascii_lower(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return value;
}

std::string replace_all(
    std::string value,
    const std::string& marker,
    const std::string& replacement) {
    std::size_t offset = 0;
    while ((offset = value.find(marker, offset)) != std::string::npos) {
        value.replace(offset, marker.size(), replacement);
        offset += replacement.size();
    }
    return value;
}

std::string strip_think(std::string value) {
    value = trim(value);
    std::string lower = ascii_lower(value);
    std::size_t cursor = 0;
    while (true) {
        const auto begin = lower.find("<think>", cursor);
        if (begin == std::string::npos) break;
        const auto end = lower.find("</think>", begin + 7);
        if (end == std::string::npos) break;
        value.erase(begin, end + 8 - begin);
        lower.erase(begin, end + 8 - begin);
        cursor = begin;
    }
    const auto trailing = ascii_lower(value).rfind("</think>");
    if (trailing != std::string::npos) {
        const std::string tail = trim(value.substr(trailing + 8));
        if (!tail.empty()) value = tail;
    }
    value = replace_all(std::move(value), "<think>", "");
    value = replace_all(std::move(value), "</think>", "");
    return trim(value);
}

std::string json_text(const Json::Value& value) {
    Json::StreamWriterBuilder builder;
    builder["indentation"] = "";
    return Json::writeString(builder, value);
}

bool parse_json(const std::string& text, Json::Value& output) {
    Json::CharReaderBuilder builder;
    builder["failIfExtra"] = true;
    builder["rejectDupKeys"] = true;
    std::string errors;
    std::istringstream input(text);
    return Json::parseFromStream(builder, input, &output, &errors);
}

struct HttpOutput {
    std::string body;
    std::function<void(const std::string&)> on_bytes;
    std::exception_ptr error;
};

std::size_t write_callback(
    const char* data,
    std::size_t size,
    std::size_t count,
    void* output) {
    const std::size_t bytes = size * count;
    auto& result = *static_cast<HttpOutput*>(output);
    try {
        if (result.on_bytes) result.on_bytes(std::string(data, bytes));
        else result.body.append(data, bytes);
        return bytes;
    } catch (...) {
        // Never unwind through libcurl's C callback.
        result.error = std::current_exception();
        return 0;
    }
}

std::string http_request(
    const std::string& method,
    const std::string& url,
    const std::string& body,
    double timeout_seconds,
    double total_timeout_seconds = 0.0,
    const std::function<void(const std::string&)>& on_bytes = {}) {
    CurlHandle curl;
    if (curl.value == nullptr) throw std::runtime_error("curl_easy_init failed");
    HttpOutput response{{}, on_bytes, {}};
    CurlHeaders headers;
    headers.value = curl_slist_append(headers.value, "Content-Type: application/json");
    curl_easy_setopt(curl.value, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl.value, CURLOPT_HTTPHEADER, headers.value);
    curl_easy_setopt(curl.value, CURLOPT_WRITEFUNCTION, write_callback);
    curl_easy_setopt(curl.value, CURLOPT_WRITEDATA, &response);
    curl_easy_setopt(curl.value, CURLOPT_NOSIGNAL, 1L);
    // The previous Python bridge deliberately removed proxy variables before
    // contacting the loopback model service.
    curl_easy_setopt(curl.value, CURLOPT_PROXY, "");
    curl_easy_setopt(curl.value, CURLOPT_CONNECTTIMEOUT_MS,
                     static_cast<long>(std::max(0.1, timeout_seconds) * 1000.0));
    // inference_timeout was not used as a total inference deadline by the
    // Python OpenAI client.  Keep it as the connection timeout only; a 5 s
    // total deadline can abort a healthy request on the Orin.
    if (total_timeout_seconds > 0.0) {
        curl_easy_setopt(
            curl.value, CURLOPT_TIMEOUT_MS,
            static_cast<long>(std::max(0.1, total_timeout_seconds) * 1000.0));
    } else {
        curl_easy_setopt(curl.value, CURLOPT_TIMEOUT_MS, 0L);
    }
    if (method == "POST") {
        curl_easy_setopt(curl.value, CURLOPT_POST, 1L);
        curl_easy_setopt(curl.value, CURLOPT_POSTFIELDS, body.c_str());
        curl_easy_setopt(curl.value, CURLOPT_POSTFIELDSIZE,
                         static_cast<long>(body.size()));
    }
    const CURLcode status = curl_easy_perform(curl.value);
    if (response.error) std::rethrow_exception(response.error);
    if (status != CURLE_OK) {
        throw std::runtime_error(std::string("model HTTP request failed: ") +
                                 curl_easy_strerror(status));
    }
    long http_status = 0;
    curl_easy_getinfo(curl.value, CURLINFO_RESPONSE_CODE, &http_status);
    if (http_status < 200 || http_status >= 300) {
        throw std::runtime_error(
            "model HTTP status " + std::to_string(http_status) + ": " + response.body);
    }
    return response.body;
}

// Content arrives as SSE events, independently of TCP/UTF-8 packet boundaries.
// reasoning_content is deliberately ignored. Also hide <think> spans when a
// server emits them in content despite enable_thinking=false.
class AnswerStream final {
 public:
    explicit AnswerStream(std::function<void(const std::string&)> emit)
        : emit_(std::move(emit)) {}

    void receive(const std::string& bytes) {
        wire_ += bytes;
        if (wire_.size() > 1024 * 1024) throw std::runtime_error("oversized model stream event");
        std::size_t end;
        while ((end = wire_.find('\n')) != std::string::npos) {
            auto line = wire_.substr(0, end);
            wire_.erase(0, end + 1);
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (line.empty()) dispatch();
            else if (line.compare(0, 5, "data:") == 0) {
                auto data = line.substr(5);
                if (!data.empty() && data.front() == ' ') data.erase(0, 1);
                if (!event_.empty()) event_ += '\n';
                event_ += data;
                if (event_.size() > 1024 * 1024) throw std::runtime_error("oversized model stream event");
            }
        }
    }

    std::string finish() {
        if (!done_) throw std::runtime_error("model stream ended before [DONE]");
        if (!finished_) throw std::runtime_error("model stream ended without a finish reason");
        filter(true);
        if (thinking_) throw std::runtime_error("model returned unfinished thinking");
        if (trim(answer_).empty()) throw std::runtime_error("model returned an empty answer");
        return answer_;
    }

 private:
    void dispatch() {
        const auto data = std::exchange(event_, {});
        if (data.empty()) return;
        if (done_) throw std::runtime_error("model stream data after [DONE]");
        if (data == "[DONE]") { done_ = true; return; }
        Json::Value root;
        if (!parse_json(data, root)) throw std::runtime_error("malformed model stream event");
        if (root.isMember("error")) throw std::runtime_error("model stream error: " + json_text(root["error"]));
        if (!root["choices"].isArray()) throw std::runtime_error("model stream choices missing");
        if (root["choices"].empty()) return; // Usage-only event.
        const auto& choice = root["choices"][0];
        if (choice["finish_reason"].isString()) {
            const auto reason = choice["finish_reason"].asString();
            if (reason != "stop") throw std::runtime_error("model answer interrupted: " + reason);
            finished_ = true;
        }
        const auto& content = choice["delta"]["content"];
        if (content.isNull()) return; // Role/reasoning/finish event.
        if (!content.isString()) throw std::runtime_error("model stream content is not text");
        pending_ += content.asString();
        if (answer_.size() + pending_.size() > 1024 * 1024)
            throw std::runtime_error("oversized model answer");
        filter(false);
    }

    void filter(bool final) {
        while (!pending_.empty()) {
            const std::string marker = thinking_ ? "</think>" : "<think>";
            const auto lower = ascii_lower(pending_);
            const auto found = lower.find(marker);
            if (found != std::string::npos) {
                if (!thinking_) output(pending_.substr(0, found));
                pending_.erase(0, found + marker.size());
                thinking_ = !thinking_;
                continue;
            }
            std::size_t keep = 0;
            if (!final) {
                for (std::size_t n = 1; n < marker.size() && n <= lower.size(); ++n)
                    if (lower.compare(lower.size() - n, n, marker, 0, n) == 0) keep = n;
            }
            if (!thinking_) output(pending_.substr(0, pending_.size() - keep));
            pending_.erase(0, pending_.size() - keep);
            break;
        }
    }

    void output(const std::string& text) {
        if (text.empty()) return;
        answer_ += text;
        emit_(text);
    }

    std::function<void(const std::string&)> emit_;
    std::string wire_, event_, pending_, answer_;
    bool thinking_ = false;
    bool done_ = false;
    bool finished_ = false;
};

std::string base64(const std::vector<unsigned char>& input) {
    static constexpr char alphabet[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string output;
    output.reserve(((input.size() + 2) / 3) * 4);
    for (std::size_t index = 0; index < input.size(); index += 3) {
        const std::uint32_t a = input[index];
        const std::uint32_t b = index + 1 < input.size() ? input[index + 1] : 0;
        const std::uint32_t c = index + 2 < input.size() ? input[index + 2] : 0;
        const std::uint32_t value = (a << 16) | (b << 8) | c;
        output.push_back(alphabet[(value >> 18) & 0x3f]);
        output.push_back(alphabet[(value >> 12) & 0x3f]);
        output.push_back(index + 1 < input.size() ? alphabet[(value >> 6) & 0x3f] : '=');
        output.push_back(index + 2 < input.size() ? alphabet[value & 0x3f] : '=');
    }
    return output;
}

struct PreparedImage {
    std::string data_url;
    int original_width = 0;
    int original_height = 0;
    int content_width = 0;
    int content_height = 0;
};

constexpr int kImageCanvas = 448;

PreparedImage prepare_image(const cv::Mat& image) {
    if (image.empty()) throw std::invalid_argument("VLM image is empty");
    PreparedImage prepared;
    prepared.original_width = image.cols;
    prepared.original_height = image.rows;
    std::vector<unsigned char> encoded;
    {
        cv::Mat resized;
        const double maximum_scale = std::min(1.0, 4096.0 / std::max(image.cols, image.rows));
        const bool shrink = maximum_scale < 1.0;
        if (shrink) {
            cv::resize(image, resized,
                       cv::Size(std::max(1, static_cast<int>(std::nearbyint(image.cols * maximum_scale))),
                                std::max(1, static_cast<int>(std::nearbyint(image.rows * maximum_scale)))),
                       0.0, 0.0, cv::INTER_LANCZOS4);
        }
        const cv::Mat& source = shrink ? resized : image;
        if (!cv::imencode(".jpg", source, encoded, {cv::IMWRITE_JPEG_QUALITY, 90})) {
            throw std::runtime_error("VLM JPEG encoding failed");
        }
    }
    const cv::Mat decoded = cv::imdecode(encoded, cv::IMREAD_COLOR);
    if (decoded.empty()) throw std::runtime_error("VLM JPEG decoding failed");
    const double scale = static_cast<double>(kImageCanvas) / std::max(decoded.cols, decoded.rows);
    prepared.content_width = std::max(1, static_cast<int>(std::nearbyint(decoded.cols * scale)));
    prepared.content_height = std::max(1, static_cast<int>(std::nearbyint(decoded.rows * scale)));
    cv::Mat content;
    cv::resize(decoded, content,
               cv::Size(prepared.content_width, prepared.content_height),
               0.0, 0.0, cv::INTER_CUBIC);
    // Same geometry as the Qwen3.5 test adapter: top-left aligned content,
    // right/bottom gray padding. OpenCV and Pillow resampling are not bitwise identical.
    cv::Mat canvas(kImageCanvas, kImageCanvas, CV_8UC3, cv::Scalar(114, 114, 114));
    content.copyTo(canvas(cv::Rect(0, 0, prepared.content_width, prepared.content_height)));
    if (!cv::imencode(".png", canvas, encoded)) {
        throw std::runtime_error("VLM PNG encoding failed");
    }
    prepared.data_url = "data:image/png;base64," + base64(encoded);
    return prepared;
}

// llama.cpp constrains the response shape. Coordinate order and padding
// still require validation against the original image.
constexpr char kGroundingGrammar[] = R"gbnf(root ::= bbox
bbox ::= "false" | "[" coord sep coord sep coord sep coord "]"
coord ::= [0-9] | [1-9] [0-9] | [1-9] [0-9] [0-9] | "1000"
sep ::= "," " "?
)gbnf";

std::string search_prompt(const std::string& target) {
    return "You will receive the currently observed RGB image.\n"
           "Please determine whether you can see the " + target +
           " in the currently observed RGB image. If you can, reply true; otherwise, reply false.\n"
           "Return only true or false, without a label or other text.";
}

std::string navigation_prompt(const std::string& target) {
    return "You will receive the currently observed RGB image. Give the bounding box of the " + target +
           " you see.\nReturn only [x1,y1,x2,y2], without a label or other text.";
}

std::string final_answer(const std::string& text) {
    const auto lower = ascii_lower(text);
    std::size_t cursor = 0;
    while ((cursor = lower.find("<think>", cursor)) != std::string::npos) {
        const auto end = lower.find("</think>", cursor + 7);
        if (end == std::string::npos) {
            throw std::runtime_error("VLM returned unfinished thinking without a final answer");
        }
        cursor = end + 8;
    }
    std::string answer = strip_think(text);
    if (answer.compare(0, 3, "```") == 0) {
        if (answer.size() < 6 || answer.compare(answer.size() - 3, 3, "```") != 0) {
            throw std::runtime_error("VLM returned an unfinished code fence");
        }
        answer = trim(answer.substr(3, answer.size() - 6));
        if (ascii_lower(answer).compare(0, 4, "json") == 0 &&
            (answer.size() == 4 || std::isspace(static_cast<unsigned char>(answer[4])))) {
            answer = trim(answer.substr(4));
        }
    }
    return answer;
}

bool parse_visibility(const std::string& text) {
    std::string answer = final_answer(text);
    std::string normalized = ascii_lower(answer);
    if (!normalized.empty() && normalized.back() == '.') normalized.pop_back();
    if (normalized == "true") return true;
    if (normalized == "false") return false;
    // Accept the previous explicit boolean envelope, but never infer presence
    // from numbers, arrays, explanations or malformed output.
    Json::Value object;
    if (parse_json(answer, object) && object.isObject() && object.size() == 1 &&
        object.isMember("vis_first")) {
        const auto& value = object["vis_first"];
        if (value.isBool()) return value.asBool();
        if (value.isString()) {
            normalized = ascii_lower(trim(value.asString()));
            if (normalized == "true") return true;
            if (normalized == "false") return false;
        }
    }
    throw std::runtime_error("VLM visibility answer must be an explicit true or false");
}

std::optional<std::array<double, 4>> scaled_bbox(
    const Json::Value& value,
    const PreparedImage& image) {
    if (value.isNull()) return std::nullopt;
    if (value.isBool() && !value.asBool()) return std::nullopt;
    if (value.isString()) {
        const auto normalized = ascii_lower(trim(value.asString()));
        if (normalized == "none" || normalized == "null" || normalized == "false")
            return std::nullopt;
    }
    if (value.isArray() && value.empty()) return std::nullopt;
    if (!value.isArray() || value.size() != 4)
        throw std::runtime_error("VLM bounding box must contain exactly four coordinates");
    std::array<double, 4> result{};
    for (Json::ArrayIndex index = 0; index < 4; ++index) {
        if (!value[index].isNumeric())
            throw std::runtime_error("VLM bounding box contains a nonnumeric coordinate");
        const double raw = value[index].asDouble();
        if (!std::isfinite(raw))
            throw std::runtime_error("VLM bounding box contains a nonfinite coordinate");
        result[index] = raw;
    }
    if (std::all_of(result.begin(), result.end(), [](double v) { return v == 0.0; }))
        return std::nullopt;
    if (result[0] >= result[2] || result[1] >= result[3])
        throw std::runtime_error("VLM bounding box has reversed or zero-area coordinates");
    for (std::size_t index = 0; index < result.size(); ++index) {
        const bool horizontal = index % 2 == 0;
        const double content = horizontal ? image.content_width : image.content_height;
        const double original = horizontal ? image.original_width : image.original_height;
        const double canvas_pixel = result[index] * kImageCanvas / 1000.0;
        result[index] = std::clamp(canvas_pixel, 0.0, content) * original / content;
    }
    if (result[0] >= result[2] || result[1] >= result[3])
        throw std::runtime_error("VLM bounding box is outside the image or entirely in padding");
    return result;
}

std::optional<std::array<double, 4>> parse_bbox(
    const std::string& text, const PreparedImage& image) {
    Json::Value value;
    if (!parse_json(final_answer(text), value))
        throw std::runtime_error("VLM bounding box answer is malformed");
    if (value.isObject()) {
        if (value.size() != 1 || !value.isMember("bbox_2d"))
            throw std::runtime_error("VLM bounding box envelope is malformed");
        return scaled_bbox(value["bbox_2d"], image);
    }
    return scaled_bbox(value, image);
}

}  // namespace

VlmClient::VlmClient(
    std::string base_url,
    double timeout_seconds)
    : base_url_(std::move(base_url)),
      timeout_seconds_(std::max(0.1, timeout_seconds)) {
    while (!base_url_.empty() && base_url_.back() == '/') base_url_.pop_back();
    static const int initialized = []() {
        return curl_global_init(CURL_GLOBAL_DEFAULT) == CURLE_OK ? 1 : 0;
    }();
    if (initialized == 0) throw std::runtime_error("curl_global_init failed");
}

std::string VlmClient::resolve_model(double total_timeout_seconds) {
    const std::string response =
        http_request(
            "GET", base_url_ + "/models", {}, timeout_seconds_,
            total_timeout_seconds);
    Json::Value root;
    if (!parse_json(response, root) || !root["data"].isArray() ||
        root["data"].empty() || !root["data"][0]["id"].isString()) {
        throw std::runtime_error("model list response is malformed");
    }
    return root["data"][0]["id"].asString();
}

std::string VlmClient::invoke_indexed(
    const cv::Mat& marked, const std::string& prompt, const std::string& grammar) {
    std::vector<unsigned char> jpeg;
    if (grammar.empty() || !cv::imencode(".jpg", marked, jpeg, {cv::IMWRITE_JPEG_QUALITY, 94}))
        throw std::runtime_error("invalid indexed waypoint request");
    return invoke("data:image/jpeg;base64," + base64(jpeg), prompt, 0.0, 196, {}, false, false, grammar);
}

std::string VlmClient::invoke(
    const std::string& image_url,
    const std::string& prompt,
    double total_timeout_seconds,
    int max_tokens,
    const std::function<void(const std::string&)>& on_delta,
    bool single_stage_grounding,
    bool cache_prompt,
    const std::string& grammar) {
    std::lock_guard<std::mutex> guard(lock_);
    const auto request_started = std::chrono::steady_clock::now();
    const auto remaining_timeout = [&]() -> double {
        if (total_timeout_seconds <= 0.0) return 0.0;
        const double elapsed_seconds = std::chrono::duration<double>(
            std::chrono::steady_clock::now() - request_started).count();
        const double remaining_seconds = total_timeout_seconds - elapsed_seconds;
        if (remaining_seconds <= 0.0) {
            throw std::runtime_error("model request deadline exceeded");
        }
        return remaining_seconds;
    };
    Json::Value messages(Json::arrayValue);
    Json::Value content(Json::arrayValue);
    Json::Value text;
    text["type"] = "text";
    text["text"] = grammar.empty() ? "\n" + prompt : prompt;
    Json::Value image_item;
    image_item["type"] = "image_url";
    image_item["image_url"]["url"] = image_url;
    content.append(image_item);
    content.append(text);
    Json::Value user;
    user["role"] = "user";
    user["content"] = content;
    messages.append(user);

    Json::Value request;
    request["model"] = resolve_model(remaining_timeout());
    request["messages"] = messages;
    request["temperature"] = 0.0;
    request["top_p"] = 1.0;
    request["max_tokens"] = max_tokens;
    request["stream"] = static_cast<bool>(on_delta);
    request["cache_prompt"] = cache_prompt;
    if (single_stage_grounding) request["grammar"] = kGroundingGrammar;
    if (!grammar.empty()) request["grammar"] = grammar;
    request["chat_template_kwargs"]["enable_thinking"] = false;
    if (on_delta) {
        AnswerStream stream(on_delta);
        http_request("POST", base_url_ + "/chat/completions", json_text(request),
                     timeout_seconds_, remaining_timeout(),
                     [&](const std::string& bytes) { stream.receive(bytes); });
        return stream.finish();
    }
    const std::string response = http_request(
        "POST", base_url_ + "/chat/completions", json_text(request),
        timeout_seconds_, remaining_timeout());
    Json::Value root;
    if (!parse_json(response, root) || !root["choices"].isArray() ||
        root["choices"].empty()) {
        throw std::runtime_error("chat completion response is malformed");
    }
    if ((single_stage_grounding || !grammar.empty()) &&
        (root["choices"].size() != 1 || root["choices"][0]["finish_reason"] != "stop"))
        throw std::runtime_error("single-stage model response was incomplete");
    const Json::Value& content_value = root["choices"][0]["message"]["content"];
    if (content_value.isString()) return content_value.asString();
    if (content_value.isArray()) {
        std::string combined;
        for (const auto& item : content_value) {
            if (item.isString()) combined += item.asString();
            else if (item["text"].isString()) combined += item["text"].asString();
        }
        if (!combined.empty()) return combined;
    }
    throw std::runtime_error("chat completion content is missing");
}

NativeVlmObservation VlmClient::search_and_locate(
    const cv::Mat& image,
    const std::string& target) {
    return search_and_locate(image, target, "bbox_or_false");
}

NativeVlmObservation VlmClient::search_and_locate(
    const ImmutableImage& image, const std::string& target) {
    return search_and_locate(image.pixels_, target);
}

NativeVlmObservation VlmClient::search_and_locate(
    const ImmutableImage& image, const std::string& target,
    const std::string& grounding_mode) {
    return search_and_locate(image.pixels_, target, grounding_mode);
}

NativeVlmObservation VlmClient::search_two_stage(
    const cv::Mat& image, const std::string& target) {
    NativeVlmObservation result;
    try {
        const auto prepared = prepare_image(image);
        // Opt in only for this pair. Standalone visibility, chat and
        // single-stage localization keep their original cache policy.
        const char* value = std::getenv("DIFF_EXEC_IMAGE_PREFIX");
        const bool reuse = value && std::string(value) == "1";
        result = check_visibility_encoded(prepared.data_url, target, 0.0, reuse);
        if (!result.request_ok || !result.visible) return result;
        const std::string navigation = invoke(
            prepared.data_url, navigation_prompt(target), 0.0, 256, {}, false, reuse);
        result.raw_response = strip_think(navigation);
        result.bbox = parse_bbox(navigation, prepared);
        result.visible = result.bbox.has_value();
        result.finish_mission = result.visible;
    } catch (const std::exception& error) {
        result.request_ok = false;
        result.visible = false;
        result.finish_mission = false;
        result.bbox.reset();
        result.raw_response = error.what();
    }
    return result;
}

NativeVlmObservation VlmClient::search_and_locate(
    const cv::Mat& image, const std::string& target,
    const std::string& grounding_mode) {
    if (grounding_mode == "two_stage") return search_two_stage(image, target);
    NativeVlmObservation result;
    try {
        if (grounding_mode != "bbox_or_false")
            throw std::invalid_argument("grounding_mode must be two_stage or bbox_or_false");
        if (trim(target).empty()) throw std::invalid_argument("grounding target is empty");
        const auto prepared = prepare_image(image);
        const std::string prompt =
            "Target: " + trim(target) + ".\n"
            "If the target is not visible, return false. Otherwise return its bounding box "
            "[x1,y1,x2,y2]. Output nothing else.";
        const auto raw = invoke(prepared.data_url, prompt, 0.0, 256, {}, true);
        result.raw_response = strip_think(raw);
        const auto answer = final_answer(raw);
        Json::Value value;
        // Noetic's JsonCpp can accept trailing garbage despite failIfExtra.
        // The grammar permits only one optional space after each comma.
        if (!parse_json(answer, value) || replace_all(answer, ", ", ",") != json_text(value))
            throw std::runtime_error("single-stage answer does not match the grounding grammar");
        if (value.isBool() && !value.asBool()) {
            result.request_ok = true;
            return result;
        }
        if (!value.isArray() || value.size() != 4)
            throw std::runtime_error("single-stage answer must be a box or false");
        for (const auto& coordinate : value) {
            if ((coordinate.type() != Json::intValue && coordinate.type() != Json::uintValue) ||
                coordinate.asDouble() < 0.0 || coordinate.asDouble() > 1000.0)
                throw std::runtime_error("single-stage box coordinates must be integers in [0,1000]");
        }
        if (value[0].asDouble() >= value[2].asDouble() || value[1].asDouble() >= value[3].asDouble())
            throw std::runtime_error("single-stage box is reversed or has zero area");
        result.bbox = scaled_bbox(value, prepared);
        if (!result.bbox) throw std::runtime_error("single-stage box is not inside the image");
        result.visible = result.finish_mission = result.request_ok = true;
    } catch (const std::exception& error) {
        result.raw_response = error.what();
    }
    return result;
}

NativeVlmAnswer VlmClient::answer_question(
    const cv::Mat& image, const std::string& question,
    double total_timeout_seconds,
    const std::function<void(const std::string&)>& on_delta) {
    NativeVlmAnswer result;
    try {
        const auto prompt = trim(question);
        if (prompt.empty() || prompt.size() > 4096)
            throw std::invalid_argument("question must contain 1 to 4096 UTF-8 bytes");
        if (!std::isfinite(total_timeout_seconds) || total_timeout_seconds <= 0.0)
            throw std::invalid_argument("invalid question timeout");
        const auto started = std::chrono::steady_clock::now();
        const auto prepared = prepare_image(image);
        const double remaining = total_timeout_seconds - std::chrono::duration<double>(
            std::chrono::steady_clock::now() - started).count();
        if (remaining <= 0.0) throw std::runtime_error("question deadline exceeded during image preparation");
        const auto raw = invoke(prepared.data_url, prompt, remaining, 512, on_delta);
        // Validate incomplete thinking, but preserve markdown in a free-form answer.
        (void)final_answer(raw);
        result.answer = on_delta ? raw : strip_think(raw);
        if (result.answer.empty()) throw std::runtime_error("model returned an empty answer");
        result.request_ok = true;
    } catch (const std::exception& error) {
        result.error = error.what();
    }
    return result;
}

NativeVlmObservation VlmClient::warmup(
    const ImmutableImage& image,
    const std::string& target,
    double total_timeout_seconds) {
    return warmup(image.pixels_, target, total_timeout_seconds);
}

NativeVlmObservation VlmClient::warmup(
    const cv::Mat& image,
    const std::string& target,
    double total_timeout_seconds) {
    return check_visibility_impl(
        image, target, std::max(0.1, total_timeout_seconds));
}

NativeVlmObservation VlmClient::check_visibility_impl(
    const cv::Mat& image,
    const std::string& target,
    double total_timeout_seconds) {
    try {
        const auto started = std::chrono::steady_clock::now();
        const auto prepared = prepare_image(image);
        if (total_timeout_seconds > 0.0) {
            total_timeout_seconds -= std::chrono::duration<double>(
                std::chrono::steady_clock::now() - started).count();
            if (total_timeout_seconds <= 0.0)
                throw std::runtime_error("model request deadline exceeded during image preparation");
        }
        return check_visibility_encoded(prepared.data_url, target, total_timeout_seconds);
    } catch (const std::exception& error) {
        NativeVlmObservation result;
        result.raw_response = error.what();
        return result;
    }
}

NativeVlmObservation VlmClient::check_visibility_encoded(
    const std::string& image_url,
    const std::string& target,
    double total_timeout_seconds,
    bool cache_prompt) {
    NativeVlmObservation result;
    try {
        const std::string visibility = invoke(
            image_url, search_prompt(target), total_timeout_seconds, 256, {}, false, cache_prompt);
        result.raw_response = strip_think(visibility);
        result.visible = parse_visibility(visibility);
        result.request_ok = true;
    } catch (const std::exception& error) {
        result.request_ok = false;
        result.visible = false;
        result.raw_response = error.what();
    }
    return result;
}

}  // namespace diff_exec
