#include "diff_exec/inference/text_command_planner.hpp"

#include <json/json.h>

#include <cmath>
#include <initializer_list>
#include <optional>
#include <set>
#include <sstream>
#include <stdexcept>

namespace diff_exec {
namespace {
using JsonValue = Json::Value;

JsonValue decode(const std::string &s) {
  Json::CharReaderBuilder b;
  b["failIfExtra"] = true;
  b["rejectDupKeys"] = true;
  std::istringstream input(s);
  JsonValue v;
  std::string error;
  if (!Json::parseFromStream(b, input, &v, &error))
    throw std::runtime_error("invalid tool response JSON");
  return v;
}

std::string trim(const std::string &s) {
  const auto first = s.find_first_not_of(" \t\r\n\f\v");
  return first == std::string::npos
             ? ""
             : s.substr(first, s.find_last_not_of(" \t\r\n\f\v") - first + 1);
}

void keys(const JsonValue &a, std::initializer_list<const char *> required,
          std::initializer_list<const char *> optional = {}) {
  if (!a.isObject())
    throw std::runtime_error("tool arguments must be an object");
  std::set<std::string> allowed;
  for (auto key : required) {
    allowed.insert(key);
    if (!a.isMember(key))
      throw std::runtime_error("missing required tool argument");
  }
  for (auto key : optional)
    allowed.insert(key);
  for (const auto &name : a.getMemberNames())
    if (!allowed.count(name))
      throw std::runtime_error("unexpected tool argument");
}

std::string text_arg(const JsonValue &a, const char *key,
                     std::size_t max = 512) {
  if (!a[key].isString())
    throw std::runtime_error("tool argument must be a string");
  const auto s = trim(a[key].asString());
  if (s.empty() || s.size() > max || s.find('\0') != std::string::npos)
    throw std::runtime_error("empty or oversized tool argument");
  return s;
}

std::string enum_arg(const JsonValue &a, const char *key,
                     std::initializer_list<const char *> values) {
  const auto s = text_arg(a, key);
  for (auto v : values)
    if (s == v)
      return s;
  throw std::runtime_error("invalid tool argument enum");
}

double numeric(const JsonValue &a, const char *key) {
  if (!a[key].isNumeric() || !std::isfinite(a[key].asDouble()))
    throw std::runtime_error("tool argument must be a finite number");
  return a[key].asDouble();
}

std::optional<double> distance_arg(const JsonValue &a, const char *key) {
  if (a[key].isNull())
    return {};
  const double d = numeric(a, key);
  if (d <= 0)
    throw std::runtime_error("distance must be positive");
  return d;
}

int clock_arg(const JsonValue &a) {
  const auto type = a["clock_hour"].type();
  if ((type != Json::intValue && type != Json::uintValue) ||
      a["clock_hour"].asDouble() < 1 ||
      a["clock_hour"].asDouble() > 12)
    throw std::runtime_error("clock_hour must be an integer in [1,12]");
  return a["clock_hour"].asInt();
}

ParsedCommand command_from_tool(const std::string &name,
                                const JsonValue &a) {
  ParsedCommand c;
  c.name = name;
  if (name == "basic_flight.translate") {
    keys(a, {"direction", "distance_m"});
    c.kind = CommandKind::Translation;
    c.move_direction = enum_arg(a, "direction",
                                {"forward", "backward", "left", "right", "up",
                                 "down", "forward_left", "forward_right",
                                 "backward_left", "backward_right"});
    c.distance = distance_arg(a, "distance_m");
    if (!c.distance)
      throw std::runtime_error("translation requires distance");
    if (c.move_direction == "backward")
      c.move_direction = "back";
    if (c.move_direction.find('_') != std::string::npos) {
      c.nav_mode =
          c.move_direction.find("forward_") == 0 ? "forward" : "backward";
      c.side = c.move_direction.find("_left") != std::string::npos ? "left"
                                                                   : "right";
      c.move_direction = "angled";
      c.yaw_delta_degrees = 45.0;
    }
    c.raw = "定距移动 " + std::to_string(*c.distance) + " m";
  } else if (name == "basic_flight.translate_clock") {
    keys(a, {"clock_hour", "distance_m"});
    c.kind = CommandKind::Translation;
    c.move_direction = "clock";
    c.clock_hour = clock_arg(a);
    c.distance = distance_arg(a, "distance_m");
    if (!c.distance)
      throw std::runtime_error("clock translation requires distance");
    c.raw = "钟点方向平移";
  } else if (name == "basic_flight.rotate_clock") {
    keys(a, {"clock_hour"});
    c.kind = CommandKind::Rotation;
    c.clock_hour = clock_arg(a);
    const int hour = c.clock_hour % 12;
    c.yaw_delta_degrees = hour <= 6 ? -30.0 * hour : 30.0 * (12 - hour);
    c.raw = "钟点方向转向";
  } else if (name == "basic_flight.rotate") {
    keys(a, {"direction", "angle_deg"});
    c.kind = CommandKind::Rotation;
    const auto direction = enum_arg(a, "direction", {"left", "right"});
    const double angle = numeric(a, "angle_deg");
    if (angle <= 0 || angle > 180)
      throw std::runtime_error("rotation angle must be in (0,180]");
    c.yaw_delta_degrees = direction == "left" ? angle : -angle;
    c.raw = "原地旋转 " + std::to_string(c.yaw_delta_degrees) + "°";
  } else if (name == "basic_flight.return") {
    keys(a, {"target"});
    c.kind = CommandKind::Return;
    c.return_target = enum_arg(a, "target", {"origin", "previous"});
    c.raw = c.return_target == "origin" ? "返回起点" : "返回上一位置";
  } else if (name == "basic_flight.return_to_object") {
    keys(a, {"object"});
    c.kind = CommandKind::Return;
    c.return_target = "object";
    c.object_name = text_arg(a, "object");
    c.raw = "返回" + c.object_name;
  } else if (name == "navigation.target") {
    keys(a, {"object", "bearing"}, {"distance_m"});
    c.kind = CommandKind::Search;
    c.object_name = text_arg(a, "object");
    const auto bearing =
        enum_arg(a, "bearing", {"none", "left", "right", "above", "front"});
    c.distance = distance_arg(a, "distance_m");
    c.nav_mode = "basic";
    if (bearing == "left" || bearing == "right") {
      c.nav_mode = "side";
      c.side = bearing;
    } else if (bearing == "above") {
      c.nav_mode = "above";
      c.side = "up";
    } else if (bearing == "front")
      c.nav_mode = "front";
    else if (c.distance)
      throw std::runtime_error("distance requires a relative bearing");
    c.raw = "前往" + c.object_name;
  } else
    throw std::runtime_error("unknown or reserved tool: " + name);
  return c;
}

} // namespace

std::optional<TextCommandPlan>
parse_direct_tool_call(const std::string &prompt, bool *is_local_control,
                       std::string *request_id) {
  if (is_local_control)
    *is_local_control = false;
  if (request_id)
    request_id->clear();
  const auto trimmed = trim(prompt);
  if (trimmed.empty() || trimmed.front() != '{')
    return {};
  JsonValue payload;
  try {
    payload = decode(trimmed);
  } catch (...) {
    return {};
  }
  if (!payload.isObject() || !payload.isMember("schema"))
    return {};
  if (!payload["schema"].isString() ||
      payload["schema"].asString() != "diff_exec.tool_call/v1")
    return {};
  TextCommandPlan plan;
  if (payload.isMember("id"))
    plan.request_id = text_arg(payload, "id", 256);
  if (request_id)
    *request_id = plan.request_id;
  if (payload.isMember("control")) {
    keys(payload, {"schema", "control"}, {"id"});
    const auto control =
        enum_arg(payload, "control", {"takeoff", "landing", "emergency-stop"});
    ParsedCommand c;
    c.raw = control;
    c.name = control;
    if (control == "takeoff")
      c.kind = CommandKind::Takeoff;
    else if (control == "landing")
      c.kind = CommandKind::Landing;
    else
      c.kind = CommandKind::EmergencyStop;
    plan.commands.push_back(std::move(c));
    if (is_local_control)
      *is_local_control = true;
    return plan;
  }
  keys(payload, {"schema", "tool", "arguments"}, {"id"});
  const auto name = text_arg(payload, "tool", 128);
  const auto &args = payload["arguments"];
  if (name == "respond.answer") {
    keys(args, {"text"});
    plan.answer = text_arg(args, "text", 4096);
  } else {
    plan.commands.push_back(command_from_tool(name, args));
  }
  return plan;
}

} // namespace diff_exec
