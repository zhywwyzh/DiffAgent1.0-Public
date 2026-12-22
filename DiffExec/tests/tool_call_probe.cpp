// Read a single wire request on stdin. Exercise the production parser, including
// the ID available to the FSM when a v1 request fails argument validation.
#include "diff_exec/inference/text_command_planner.hpp"

#include <json/json.h>
#include <iostream>
#include <sstream>
#include <stdexcept>

int main() {
  std::ostringstream input;
  input << std::cin.rdbuf();
  Json::Value output;
  bool control = false;
  std::string request_id;
  try {
    const auto plan = diff_exec::parse_direct_tool_call(input.str(), &control, &request_id);
    output["accepted"] = plan.has_value();
    if (plan) {
      output["id"] = plan->request_id;
      if (!plan->answer.empty()) {
        output["answer"] = plan->answer;
      } else {
        const auto& c = plan->commands.at(0);
        output[control ? "control" : "tool"] = c.name;
        output["object"] = c.object_name;
        output["mode"] = c.nav_mode;
        output["side"] = c.side;
        output["target"] = c.return_target;
        output["move"] = c.move_direction;
        output["clock"] = c.clock_hour;
        output["yaw"] = c.yaw_delta_degrees;
        if (c.distance) output["distance"] = *c.distance;
      }
    }
  } catch (const std::runtime_error& error) {
    output["accepted"] = false;
    output["error"] = error.what();
  }
  output["request_id"] = request_id;
  std::cout << output << '\n';
}
