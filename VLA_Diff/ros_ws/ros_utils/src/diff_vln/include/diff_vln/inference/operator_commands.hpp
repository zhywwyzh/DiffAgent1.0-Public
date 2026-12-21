#pragma once

#include <optional>
#include <string>

#include "diff_vln/types/parsed_command.hpp"

namespace diff_vln {
// Normalize labels when matching return commands against recorded objects.
std::string clean_native_object_name(const std::string& text);

// Standalone operator controls only. Never infer flight controls with a model.
std::optional<ParsedCommand>
parse_native_operator_command(const std::string &text);
} // namespace diff_vln
