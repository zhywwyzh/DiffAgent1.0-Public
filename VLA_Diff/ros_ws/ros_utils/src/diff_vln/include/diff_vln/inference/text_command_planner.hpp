#pragma once
#include <functional>

#include "diff_vln/types/parsed_command.hpp"
namespace diff_vln {
struct TextCommandPlan {
  std::vector<ParsedCommand> commands;
  std::string answer;
};
// Operator controls are local; other inputs use at most one inference request.
// Throws on invalid output; never retries or starts a tool-result conversation.
TextCommandPlan plan_native_tools(const std::string &base_url,
                                 const std::string &prompt,
                                 double timeout_seconds = 30.0,
                                 const std::function<bool()> &cancelled = {});
// The same catalog used for requests; useful for inspection without a model.
std::string native_tool_definitions_json();
std::string native_tool_system_prompt();
} // namespace diff_vln
