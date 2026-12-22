#pragma once
#include <optional>
#include <string>
#include <vector>

#include "diff_exec/types/parsed_command.hpp"

namespace diff_exec {

struct TextCommandPlan {
  std::vector<ParsedCommand> commands;
  std::string answer;
  std::string request_id;
};

// Parses a pre-validated structured tool call (`schema: "diff_exec.tool_call/v1"`).
// Returns std::nullopt when the input is not a `diff_exec.tool_call/v1` envelope.
// Throws std::runtime_error on invalid tool names or arguments inside the envelope.
// A valid envelope ID is available even when argument parsing throws.
std::optional<TextCommandPlan>
parse_direct_tool_call(const std::string &prompt,
                       bool *is_local_control = nullptr,
                       std::string *request_id = nullptr);

} // namespace diff_exec
