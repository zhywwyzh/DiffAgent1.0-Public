#include "diff_vln/inference/text_command_planner.hpp"
#include "diff_vln/inference/operator_commands.hpp"

#include <curl/curl.h>
#include <json/json.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <memory>
#include <set>
#include <sstream>
#include <stdexcept>

namespace diff_vln {
namespace {
using JsonValue = Json::Value;
constexpr std::size_t kMaxCalls = 1;

std::string encode(const JsonValue &v) {
  Json::StreamWriterBuilder b;
  b["indentation"] = "";
  return Json::writeString(b, v);
}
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
JsonValue string_enum(std::initializer_list<const char *> values) {
  JsonValue v(Json::objectValue);
  v["type"] = "string";
  for (auto s : values)
    v["enum"].append(s);
  return v;
}
JsonValue text_schema(const char *description, bool nullable = false) {
  JsonValue v(Json::objectValue);
  if (nullable) {
    v["type"].append("string");
    v["type"].append("null");
  } else
    v["type"] = "string";
  v["minLength"] = 1;
  v["description"] = description;
  return v;
}
JsonValue number_schema(const char *description, bool nullable = false) {
  JsonValue v(Json::objectValue);
  if (nullable) {
    v["type"].append("number");
    v["type"].append("null");
  } else
    v["type"] = "number";
  v["description"] = description;
  return v;
}
JsonValue catalog() {
  JsonValue out(Json::arrayValue);
  auto add = [&](const char *name, const char *description,
                 const JsonValue &properties,
                 std::initializer_list<const char *> required) {
    JsonValue f;
    f["name"] = name;
    f["description"] = description;
    f["strict"] = true;
    f["parameters"]["type"] = "object";
    f["parameters"]["properties"] = properties;
    f["parameters"]["required"] = JsonValue(Json::arrayValue);
    for (auto key : required)
      f["parameters"]["required"].append(key);
    f["parameters"]["additionalProperties"] = false;
    JsonValue t;
    t["type"] = "function";
    t["function"] = f;
    out.append(t);
  };
  JsonValue p(Json::objectValue);
  p["direction"] = string_enum({"forward", "backward", "left", "right", "up",
                                "down", "forward_left", "forward_right",
                                "backward_left", "backward_right"});
  p["distance_m"] = number_schema("移动距离，米，正数。");
  p["distance_m"]["exclusiveMinimum"] = 0;
  add("basic_flight.translate",
      "Move the DRONE itself a measured distance, WITHOUT any named object. "
      "Never use for object arrival. Diagonals are 45 degrees.",
      p, {"direction", "distance_m"});
  p = JsonValue(Json::objectValue);
  p["clock_hour"]["type"] = "integer";
  p["clock_hour"]["minimum"] = 1;
  p["clock_hour"]["maximum"] = 12;
  p["clock_hour"]["description"] =
      "Requested clock hour exactly: "
      "一=1,二=2,三=3,四=4,五=5,六=6,七=7,八=8,九=9,十=10,十一=11,十二=12.";
  p["distance_m"] = number_schema("平移总距离，米，正数。");
  p["distance_m"]["exclusiveMinimum"] = 0;
  add("basic_flight.translate_clock",
      "向钟点方向平移，12前3右6后9左，保持机头。", p,
      {"clock_hour", "distance_m"});
  p.removeMember("distance_m");
  add("basic_flight.rotate_clock",
      "Turn towards an explicitly stated clock/o-clock/点钟 direction, not "
      "degrees. Use rotate for a degree angle.",
      p, {"clock_hour"});
  p = JsonValue(Json::objectValue);
  p["direction"] = string_enum({"left", "right"});
  p["angle_deg"] = number_schema("旋转角度，度，正数。");
  p["angle_deg"]["exclusiveMinimum"] = 0;
  p["angle_deg"]["maximum"] = 180;
  add("basic_flight.rotate", "向左或向右原地旋转。", p,
      {"direction", "angle_deg"});
  p = JsonValue(Json::objectValue);
  p["target"] = string_enum({"origin", "previous"});
  add("basic_flight.return",
      "返回起点或起飞点用origin；返回上一位置用previous。", p, {"target"});
  p = JsonValue(Json::objectValue);
  p["object"] = text_schema("已记录的目标名称，保留颜色和限定词。");
  add("basic_flight.return_to_object",
      "返回曾到达且已记录的物体位置，不重新视觉搜索。", p, {"object"});
  p = JsonValue(Json::objectValue);
  p["object"] = text_schema("目标名称，保留颜色和限定词。");
  p["bearing"] = string_enum({"none", "left", "right", "above", "front"});
  p["distance_m"] = number_schema(
      "相对目标的距离或上方净空，米；用户未指定则省略或null。", true);
  p["distance_m"]["exclusiveMinimum"] = 0;
  add("navigation.vln",
      "ALL navigation to an OBJECT: go/enter/reach/find/search; also object "
      "LEFT/RIGHT/FRONT/ABOVE. Always use this tool when a target object is "
      "named, except explicit return. No side specified: bearing=none. No "
      "distance specified: omit distance_m.",
      p, {"object", "bearing"});
  p = JsonValue(Json::objectValue);
  p["text"] = text_schema("需要澄清的问题或简短说明。");
  add("respond.answer", "无法识别或缺少必要数值时回答，不执行动作。", p,
      {"text"});
  JsonValue ordered(Json::arrayValue);
  for (const auto *name :
       {"basic_flight.translate", "basic_flight.rotate", "basic_flight.return",
        "navigation.vln", "respond.answer", "basic_flight.translate_clock",
        "basic_flight.rotate_clock", "basic_flight.return_to_object"})
    for (const auto &tool : out)
      if (tool["function"]["name"] == name)
        ordered.append(tool);
  return ordered;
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
  if (!a["clock_hour"].isIntegral() || a["clock_hour"].asDouble() < 1 ||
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
  } else if (name == "navigation.vln") {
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

struct Transfer {
  std::string body;
  const std::function<bool()> *cancelled;
};
size_t receive(char *data, size_t size, size_t count, void *ptr) {
  auto &t = *static_cast<Transfer *>(ptr);
  const size_t n = size * count;
  if (n > 2 * 1024 * 1024 || t.body.size() > 2 * 1024 * 1024 - n)
    return 0;
  t.body.append(data, n);
  return n;
}
int progress(void *ptr, curl_off_t, curl_off_t, curl_off_t, curl_off_t) {
  try {
    const auto &c = *static_cast<Transfer *>(ptr)->cancelled;
    return c && c() ? 1 : 0;
  } catch (...) {
    return 1;
  }
}
JsonValue request(const std::string &url, const JsonValue *body, double timeout,
                  const std::function<bool()> &cancelled) {
  if (timeout <= 0 || (cancelled && cancelled()))
    throw std::runtime_error("tool planning cancelled or timed out");
  std::unique_ptr<CURL, decltype(&curl_easy_cleanup)> curl(curl_easy_init(),
                                                           curl_easy_cleanup);
  if (!curl)
    throw std::runtime_error("cannot initialize tool HTTP client");
  std::unique_ptr<curl_slist, decltype(&curl_slist_free_all)> headers(
      curl_slist_append(nullptr, "Content-Type: application/json"),
      curl_slist_free_all);
  Transfer t{{}, &cancelled};
  const std::string payload = body ? encode(*body) : "";
  curl_easy_setopt(curl.get(), CURLOPT_URL, url.c_str());
  curl_easy_setopt(curl.get(), CURLOPT_PROXY, "");
  curl_easy_setopt(curl.get(), CURLOPT_NOSIGNAL, 1L);
  curl_easy_setopt(curl.get(), CURLOPT_CONNECTTIMEOUT_MS,
                   static_cast<long>(std::min(5.0, timeout) * 1000));
  curl_easy_setopt(curl.get(), CURLOPT_TIMEOUT_MS,
                   static_cast<long>(std::max(.001, timeout) * 1000));
  curl_easy_setopt(curl.get(), CURLOPT_HTTPHEADER, headers.get());
  curl_easy_setopt(curl.get(), CURLOPT_WRITEFUNCTION, receive);
  curl_easy_setopt(curl.get(), CURLOPT_WRITEDATA, &t);
  curl_easy_setopt(curl.get(), CURLOPT_NOPROGRESS, 0L);
  curl_easy_setopt(curl.get(), CURLOPT_XFERINFOFUNCTION, progress);
  curl_easy_setopt(curl.get(), CURLOPT_XFERINFODATA, &t);
  if (body) {
    curl_easy_setopt(curl.get(), CURLOPT_POST, 1L);
    curl_easy_setopt(curl.get(), CURLOPT_POSTFIELDS, payload.c_str());
    curl_easy_setopt(curl.get(), CURLOPT_POSTFIELDSIZE,
                     static_cast<long>(payload.size()));
  }
  if (curl_easy_perform(curl.get()) != CURLE_OK)
    throw std::runtime_error(
        "tool model request failed, cancelled or timed out");
  long status = 0;
  curl_easy_getinfo(curl.get(), CURLINFO_RESPONSE_CODE, &status);
  if (status < 200 || status >= 300)
    throw std::runtime_error("tool model HTTP " + std::to_string(status));
  return decode(t.body);
}
} // namespace

std::string native_tool_definitions_json() { return encode(catalog()); }

std::string native_tool_system_prompt() {
  return R"PROMPT(Classify one drone instruction into exactly ONE tool call. Do not plan substeps.
Object navigation has priority except for an explicit RETURN request: if the user names a physical target (chair, table, column, plant, person), use navigation.vln, including arrival left/right/above/in front of it. Never replace object navigation with a rotation or translation. Searching/finding/going/reaching a target all mean the same navigation task; the controller handles searching when not visible.
“移动到X前N米处”是到物体X的前方，N表示与物体的间距，不是无人机平移N米。Use navigation.vln with bearing=front and distance_m=N.
Use basic_flight.translate ONLY for moving the drone a given distance forward/backward/left/right/up/down WITHOUT an object target. Rotate uses left/right and a positive angle_deg. Return uses target origin or previous; a named object return uses return_to_object. Never invent a distance or angle.
For navigation, bearing=none unless an arrival side is explicitly requested. Omit distance_m unless specified. Preserve target qualifiers in object.
Examples:
前往白色椅子的左侧1米处 -> navigation.vln(object="白色椅子",bearing="left",distance_m=1)
移动到红色椅子前2米处 -> navigation.vln(object="红色椅子",bearing="front",distance_m=2)
向左移动1米 -> basic_flight.translate(direction="left",distance_m=1)
搜索椅子 -> navigation.vln(object="椅子",bearing="none")
返回上一位置 -> basic_flight.return(target="previous")
Additional rules: Explicit return/back requests use history: return_to_object for a named object, return(target=origin) for takeoff point. Only explicit RETURN uses a return tool. Enter a door means vln(object=door,bearing=none).
translate supports 45-degree forward_left/forward_right/backward_left/backward_right. A clock-direction measured move uses translate_clock(clock_hour,distance_m); a turn towards a clock direction uses rotate_clock(clock_hour). Clock hours are relative to the drone:12=front,3=right,6=back,9=left. Use the hour stated by the user.
Examples:
前往椅子 -> navigation.vln(object="椅子",bearing="none")
前往椅子的前方 -> navigation.vln(object="椅子",bearing="front")
进入门 -> navigation.vln(object="门",bearing="none")
返回椅子 -> basic_flight.return_to_object(object="椅子")
前往一点钟方向2米处 -> basic_flight.translate_clock(clock_hour=1,distance_m=2)
转向九点钟方向 -> basic_flight.rotate_clock(clock_hour=9)
向右前方移动4米 -> basic_flight.translate(direction="forward_right",distance_m=4)
Clock hour words map exactly: 一=1,二=2,三=3,四=4,五=5,六=6,七=7,八=8,九=9,十=10,十一=11,十二=12. Do not copy a different example hour.
turn right 90 degrees -> basic_flight.rotate(direction="right",angle_deg=90)
前往椅子前方2米处 -> navigation.vln(object="椅子",bearing="front",distance_m=2)
含物体的指令先确定目标名称。正前方的、画面中间的只描述目标位置。到物体前或与它保持距离时选 front。
移动到正前方的沙发前1米处 -> navigation.vln(object="沙发",bearing="front",distance_m=1)
飞到正前方的路灯前2米处 -> navigation.vln(object="路灯",bearing="front",distance_m=2)
靠近画面中间的桌子，停在距离桌子1米的位置 -> navigation.vln(object="桌子",bearing="front",distance_m=1)
靠近画面中间的柱子，停在距离柱身1米的位置 -> navigation.vln(object="柱子",bearing="front",distance_m=1)
向前移动1米 -> basic_flight.translate(direction="forward",distance_m=1))PROMPT";
}

TextCommandPlan plan_native_tools(const std::string &base_url,
                                 const std::string &prompt,
                                 double timeout_seconds,
                                 const std::function<bool()> &cancelled) {
  if (!std::isfinite(timeout_seconds) || timeout_seconds <= 0 ||
      timeout_seconds > 300 || trim(prompt).empty() || prompt.size() > 8192 ||
      prompt.find('\0') != std::string::npos)
    throw std::invalid_argument("invalid text planner input/timeout");
  if (cancelled && cancelled())
    throw std::runtime_error("tool planning cancelled");
  if (const auto local = parse_native_operator_command(prompt)) {
    TextCommandPlan plan;
    plan.commands.push_back(*local);
    return plan;
  }
  auto url = base_url;
  while (!url.empty() && url.back() == '/')
    url.pop_back();
  if (url.empty())
    throw std::invalid_argument("empty text model URL");
  const auto started = std::chrono::steady_clock::now();
  auto remaining = [&] {
    return timeout_seconds - std::chrono::duration<double>(
                                 std::chrono::steady_clock::now() - started)
                                 .count();
  };
  // Model discovery is metadata only, not inference. There is one completion
  // POST below.
  const auto models = request(url + "/models", nullptr, remaining(), cancelled);
  if (!models["data"].isArray() || models["data"].empty() ||
      !models["data"][0]["id"].isString())
    throw std::runtime_error("tool server returned no model");
  JsonValue body, system, user;
  body["model"] = models["data"][0]["id"];
  body["tools"] = catalog();
  body["tool_choice"] = "required";
  body["parallel_tool_calls"] = false;
  body["stream"] = false;
  body["temperature"] = 0;
  body["top_p"] = 1;
  body["seed"] = 0;
  body["max_tokens"] = 256;
  body["chat_template_kwargs"]["enable_thinking"] = false;
  body["reasoning_effort"] = "none";
  system["role"] = "system";
  system["content"] = native_tool_system_prompt();
  user["role"] = "user";
  user["content"] = prompt;
  body["messages"].append(system);
  body["messages"].append(user);
  const auto response =
      request(url + "/chat/completions", &body, remaining(), cancelled);
  if (!response["choices"].isArray() || response["choices"].size() != 1)
    throw std::runtime_error("missing or ambiguous tool choices");
  const auto &choice = response["choices"][0];
  if (!choice["finish_reason"].isString())
    throw std::runtime_error("missing tool finish reason");
  const auto finish = choice["finish_reason"].asString();
  if (finish != "stop" && finish != "tool_calls")
    throw std::runtime_error("incomplete tool response");
  const auto &msg = choice["message"];
  if (!msg.isObject() || msg["role"] != "assistant" || !msg["refusal"].isNull())
    throw std::runtime_error("invalid/refused tool message");
  const auto &calls = msg["tool_calls"];
  if (!calls.isArray() || calls.size() != kMaxCalls)
    throw std::runtime_error(
        "expected exactly one tool call; no decomposition allowed");
  const auto &call = calls[0];
  if (call["type"] != "function" || !call["id"].isString() ||
      call["id"].asString().empty() || !call["function"]["name"].isString() ||
      !call["function"]["arguments"].isString())
    throw std::runtime_error("invalid function call");
  const auto name = call["function"]["name"].asString();
  const auto args = decode(call["function"]["arguments"].asString());
  TextCommandPlan plan;
  if (name == "respond.answer") {
    keys(args, {"text"});
    plan.answer = text_arg(args, "text", 4096);
  } else
    plan.commands.push_back(command_from_tool(name, args));
  if (cancelled && cancelled())
    throw std::runtime_error("stale tool result");
  return plan;
}
} // namespace diff_vln
