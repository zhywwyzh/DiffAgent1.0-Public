#include "diff_exec/inference/operator_commands.hpp"

#include <algorithm>
#include <cctype>
#include <regex>
#include <vector>

namespace diff_exec {
namespace {

std::string trim(const std::string& value) {
    const auto first = value.find_first_not_of(" \t\r\n\f\v");
    if (first == std::string::npos) return {};
    const auto last = value.find_last_not_of(" \t\r\n\f\v");
    return value.substr(first, last - first + 1);
}

std::string ascii_lower(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return value;
}

bool starts_with(const std::string& value, const std::string& prefix) {
    return value.size() >= prefix.size() &&
        value.compare(0, prefix.size(), prefix) == 0;
}

bool ends_with(const std::string& value, const std::string& suffix) {
    return value.size() >= suffix.size() &&
        value.compare(value.size() - suffix.size(), suffix.size(), suffix) == 0;
}

std::string strip_terminal_punctuation(std::string value) {
    value = trim(value);
    static const std::vector<std::string> suffixes = {
        "。", "．", "！", "？", ".", "!", "?"};
    bool changed = true;
    while (changed) {
        changed = false;
        value = trim(value);
        for (const auto& suffix : suffixes) {
            if (ends_with(value, suffix)) {
                value.erase(value.size() - suffix.size());
                changed = true;
                break;
            }
        }
    }
    return trim(value);
}

std::string remove_prefix_icase(
    const std::string& value,
    const std::vector<std::string>& prefixes) {
    const std::string lower = ascii_lower(value);
    for (const auto& prefix : prefixes) {
        const std::string lower_prefix = ascii_lower(prefix);
        if (starts_with(lower, lower_prefix)) {
            return trim(value.substr(prefix.size()));
        }
    }
    return value;
}

}  // namespace

std::string clean_native_object_name(const std::string& text) {
    std::string value = strip_terminal_punctuation(text);
    // Strip only English articles so Chinese demonstratives remain part of the label.
    value = remove_prefix_icase(value, {"the ", "a ", "an "});
    return strip_terminal_punctuation(value);
}

std::optional<ParsedCommand>
parse_native_operator_command(const std::string &text) {
  static const auto flags = std::regex::ECMAScript | std::regex::icase;
  static const std::regex takeoff(
      R"(^\s*(?:takeoff|take\s+off|起飞)\s*(?:[.!]|。|！)?\s*$)", flags);
  static const std::regex landing(
      R"(^\s*(?:land|landing|降落|着陆)\s*(?:[.!]|。|！)?\s*$)", flags);
  static const std::regex stop(
      R"(^\s*(?:/stop|stop|emergency\s+stop|急停|紧急停止)\s*(?:[.!]|。|！)?\s*$)",
      flags);
  ParsedCommand c;
  c.raw = text;
  if (std::regex_match(text, takeoff)) {
    c.kind = CommandKind::Takeoff;
    c.name = "takeoff";
  } else if (std::regex_match(text, landing)) {
    c.kind = CommandKind::Landing;
    c.name = "landing";
  } else if (std::regex_match(text, stop)) {
    c.kind = CommandKind::EmergencyStop;
    c.name = "emergency-stop";
  } else {
    return {};
  }
  return c;
}
} // namespace diff_exec
