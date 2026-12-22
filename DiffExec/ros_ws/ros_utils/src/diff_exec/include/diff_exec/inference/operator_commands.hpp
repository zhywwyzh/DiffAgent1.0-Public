#pragma once

#include <optional>
#include <string>

#include "diff_exec/types/parsed_command.hpp"

namespace diff_exec {
// Normalize labels when matching return commands against recorded objects.
std::string clean_native_object_name(const std::string& text);

// Standalone operator controls only. Never infer flight controls with a model.
std::optional<ParsedCommand>
parse_native_operator_command(const std::string &text);
} // namespace diff_exec
