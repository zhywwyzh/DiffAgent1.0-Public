// Run the real client against the local HTTP fixture in test_alpha_vlm_grounding.py.
#include "diff_exec/algorithms/indexed_waypoint.hpp"
#include "diff_exec/inference/vlm_client.hpp"

#include <iostream>
#include <string>

#include <json/json.h>

int main(int argc, char** argv) {
    if (argc != 4) return 2;
    diff_exec::VlmClient client(argv[1]);
    const std::string mode(argv[2]);
    const cv::Mat image(480, 640, CV_8UC3, cv::Scalar::all(0));
    Json::Value result;
    if (mode == "chat") {
        const auto answer = client.answer_question(image, argv[3]);
        result["ok"] = answer.request_ok;
        result["answer"] = answer.answer;
    } else if (mode == "indexed") {
        // Only tile D7 observes a surface, at two meters.
        cv::Mat depth(image.size(), CV_16UC1, cv::Scalar(0));
        depth(cv::Rect(300, 236, 49, 44)).setTo(2000);
        diff_exec::ParsedCommand command;
        command.object_name = argv[3];
        const auto request = diff_exec::prepare_indexed_waypoint(
            image, {}, {}, {400, 400, 320, 240}, 5, command, 0.8, &depth);
        try {
            const auto reply = client.invoke_indexed(request.image, request.prompt, request.grammar);
            const auto hit = diff_exec::parse_indexed_waypoint(request, reply);
            result["ok"] = true;
            result["visible"] = hit.has_value();
            result["raw"] = reply;
        } catch (const std::exception& error) {
            result["ok"] = false;
            result["error"] = error.what();
        }
    } else {
        const auto observation = mode == "default"
            ? client.search_and_locate(image, argv[3])
            : client.search_and_locate(diff_exec::ImmutableImage::copyOf(image), argv[3], mode);
        result["ok"] = observation.request_ok;
        result["visible"] = observation.visible;
        result["finish"] = observation.finish_mission;
        result["raw"] = observation.raw_response;
        result["bbox"] = Json::nullValue;
        if (observation.bbox) {
            for (double coordinate : *observation.bbox) result["bbox"].append(coordinate);
        }
    }
    std::cout << result << '\n';
}
