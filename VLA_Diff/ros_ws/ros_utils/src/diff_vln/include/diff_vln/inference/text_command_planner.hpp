#pragma once
#include <optional>
#include <string>
#include <vector>

#include "diff_vln/types/parsed_command.hpp"

namespace diff_vln {

struct TextCommandPlan {
  std::vector<ParsedCommand> commands;
  std::string answer;
};

// Parses a pre-validated structured tool call (`schema: "diff_vln.tool_call/v1"`).
// Returns std::nullopt when the input is not a `diff_vln.tool_call/v1` envelope.
// Throws std::runtime_error on invalid tool names or arguments inside the envelope.
std::optional<TextCommandPlan>
parse_direct_tool_call(const std::string &prompt,
                       bool *is_local_control = nullptr);

} // namespace diff_vln
