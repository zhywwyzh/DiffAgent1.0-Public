#pragma once

#include <optional>
#include <string>

namespace diff_exec {

enum class CommandKind {
    Unknown,
    Search,
    EmergencyStop,
    Takeoff,
    Landing,
    Return,
    Rotation,
    Translation,
};

struct ParsedCommand {
    CommandKind kind = CommandKind::Unknown;
    std::string raw;
    std::string name;
    std::string object_name;
    std::string side;
    std::string nav_mode;
    std::string return_target;
    std::string move_direction;
    std::optional<double> distance;
    double yaw_delta_degrees = 0.0;
    int clock_hour = 0;
    int mission_type = 1;
    bool safe_mode = true;
};

}  // namespace diff_exec
