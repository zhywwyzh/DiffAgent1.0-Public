#include <algorithm>
#include <atomic>
#include <cerrno>
#include <cctype>
#include <chrono>
#include <clocale>
#include <cwchar>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <csignal>
#include <deque>
#include <iostream>
#include <mutex>
#include <optional>
#include <poll.h>
#include <set>
#include <signal.h>
#include <sstream>
#include <string>
#include <termios.h>
#include <sys/ioctl.h>
#include <thread>
#include <unistd.h>
#include <vector>

#include <json/json.h>
#include <mavros_msgs/RCIn.h>
#include <mavros_msgs/State.h>
#include <quadrotor_msgs/Px4ctrlState.h>
#include <quadrotor_msgs/ExecRequest.h>
#include <ros/ros.h>
#include <std_msgs/Bool.h>
#include <std_msgs/Int32.h>
#include <std_msgs/String.h>

#include "diff_exec/inference/operator_commands.hpp"

namespace {

Json::Value controlRequest(const std::string& name) {
  Json::Value call;
  call["schema"] = "diff_exec.tool_call/v1";
  call["control"] = name;
  return call;
}

bool readEnvelope(const std::string& input, Json::Value& value) {
  Json::CharReaderBuilder reader;
  reader["failIfExtra"] = true;
  reader["rejectDupKeys"] = true;
  std::istringstream stream(input);
  std::string error;
  return Json::parseFromStream(reader, stream, &value, &error) && value.isObject();
}

// Only set by the complete Unity launcher. A standalone terminal has no
// authority to tear down the ROS stack when the input window closes.
bool managedUnitySession() {
  const char* value = std::getenv("DIFF_EXEC_MANAGED_SESSION");
  return value && std::string(value) == "1";
}

constexpr int kCommandStatusMissionDone = 1;
constexpr int kExecStatePlan = 2;
constexpr int kExecStatePublish = 3;
constexpr int kExecStateWaitActionFinish = 4;
constexpr int kExecStateEgoFinish = 8;
constexpr int kPx4ManualCtrl = 1;
constexpr int kPx4AutoHover = 2;
constexpr int kPx4CommandCtrl = 3;
constexpr int kPx4AutoTakeoff = 4;
constexpr int kPx4AutoLand = 5;
constexpr double kControlStateTimeoutSeconds = 2.0;
constexpr double kControlReadyHoldSeconds = 0.5;
constexpr std::size_t kCommandHistoryLimit = 10;

enum class InputReadResult {
  Line,
  Interrupted,
  EndOfInput,
};

const char* px4StateName(int state) {
  switch (state) {
    case kPx4ManualCtrl: return "MANUAL_CTRL";
    case kPx4AutoHover: return "AUTO_HOVER";
    case kPx4CommandCtrl: return "CMD_CTRL";
    case kPx4AutoTakeoff: return "AUTO_TAKEOFF";
    case kPx4AutoLand: return "AUTO_LAND";
    default: return "UNKNOWN";
  }
}

std::string px4StateDescription(int state) {
  std::ostringstream output;
  output << state << u8"（" << px4StateName(state) << u8"）";
  return output.str();
}

bool px4AllowsAutonomousCommand(int state) {
  return state == kPx4AutoHover || state == kPx4CommandCtrl;
}

std::atomic<bool> g_interrupt_requested{false};

void terminalSignalHandler(int) {
  g_interrupt_requested.store(true, std::memory_order_relaxed);
}

bool decodeUtf8(const std::string& input, std::vector<std::uint32_t>& output) {
  output.clear();
  for (std::size_t index = 0; index < input.size();) {
    const auto first = static_cast<unsigned char>(input[index]);
    std::uint32_t codepoint = 0;
    std::size_t count = 0;
    if (first <= 0x7f) {
      codepoint = first;
      count = 1;
    } else if ((first & 0xe0) == 0xc0) {
      codepoint = first & 0x1f;
      count = 2;
      if (codepoint == 0) return false;
    } else if ((first & 0xf0) == 0xe0) {
      codepoint = first & 0x0f;
      count = 3;
    } else if ((first & 0xf8) == 0xf0) {
      codepoint = first & 0x07;
      count = 4;
    } else {
      return false;
    }
    if (index + count > input.size()) return false;
    for (std::size_t offset = 1; offset < count; ++offset) {
      const auto next = static_cast<unsigned char>(input[index + offset]);
      if ((next & 0xc0) != 0x80) return false;
      codepoint = (codepoint << 6) | (next & 0x3f);
    }
    if ((count == 2 && codepoint < 0x80) ||
        (count == 3 && codepoint < 0x800) ||
        (count == 4 && codepoint < 0x10000) ||
        codepoint > 0x10ffff ||
        (codepoint >= 0xd800 && codepoint <= 0xdfff)) {
      return false;
    }
    output.push_back(codepoint);
    index += count;
  }
  return true;
}

void appendUtf8(std::uint32_t codepoint, std::string& output) {
  if (codepoint <= 0x7f) {
    output.push_back(static_cast<char>(codepoint));
  } else if (codepoint <= 0x7ff) {
    output.push_back(static_cast<char>(0xc0 | (codepoint >> 6)));
    output.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
  } else if (codepoint <= 0xffff) {
    output.push_back(static_cast<char>(0xe0 | (codepoint >> 12)));
    output.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3f)));
    output.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
  } else {
    output.push_back(static_cast<char>(0xf0 | (codepoint >> 18)));
    output.push_back(static_cast<char>(0x80 | ((codepoint >> 12) & 0x3f)));
    output.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3f)));
    output.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
  }
}

bool isIgnoredControl(std::uint32_t codepoint) {
  if (codepoint <= 0x1f || (codepoint >= 0x7f && codepoint <= 0x9f)) {
    return true;
  }
  switch (codepoint) {
    case 0x00ad:
    case 0x061c:
    case 0x200b:
    case 0x200c:
    case 0x200d:
    case 0x2060:
    case 0xfeff:
      return true;
    default:
      return codepoint >= 0x202a && codepoint <= 0x202e;
  }
}

std::string trimAsciiWhitespace(const std::string& value) {
  const auto first = value.find_first_not_of(" \t\r\n\f\v");
  if (first == std::string::npos) return {};
  const auto last = value.find_last_not_of(" \t\r\n\f\v");
  return value.substr(first, last - first + 1);
}

bool normalizeControlInput(
    const std::string& input,
    std::string& normalized) {
  std::vector<std::uint32_t> codepoints;
  if (!decodeUtf8(input, codepoints)) return false;
  std::string interim;
  bool pending_space = false;
  for (std::uint32_t codepoint : codepoints) {
    if (isIgnoredControl(codepoint)) continue;
    if (codepoint == 0x3000) codepoint = ' ';
    if (codepoint >= 0xff01 && codepoint <= 0xff5e) {
      codepoint = codepoint - 0xff01 + 0x21;
    }
    if (codepoint == ' ' || codepoint == '\t' || codepoint == '\r' ||
        codepoint == '\n' || codepoint == '\f' || codepoint == '\v') {
      pending_space = !interim.empty();
      continue;
    }
    if (pending_space) interim.push_back(' ');
    pending_space = false;
    if (codepoint >= 'A' && codepoint <= 'Z') codepoint += 'a' - 'A';
    appendUtf8(codepoint, interim);
  }
  normalized = trimAsciiWhitespace(interim);
  return true;
}

std::optional<std::string> parseChatInput(const std::string& input) {
  std::string normalized;
  if (!normalizeControlInput(input, normalized) || normalized.compare(0, 5, "/chat") != 0)
    return std::nullopt;
  std::vector<std::uint32_t> codepoints;
  if (!decodeUtf8(input, codepoints)) return std::nullopt;
  const auto space = [](std::uint32_t c) {
    return c == 0x3000 || c == 0xa0 ||
        (c < 128 && std::isspace(static_cast<unsigned char>(c)));
  };
  std::size_t begin = 0, prefix = 0;
  // Match the normalized prefix, preserving case and internal spaces in the question.
  while (begin < codepoints.size() && prefix < 5) {
    const auto c = codepoints[begin++];
    if (isIgnoredControl(c) || (prefix == 0 && space(c))) continue;
    ++prefix;
  }
  auto end = codepoints.size();
  while (begin < end && space(codepoints[begin])) ++begin;
  while (end > begin && space(codepoints[end - 1])) --end;
  std::string question;
  for (auto i = begin; i < end; ++i) appendUtf8(codepoints[i], question);
  return question;
}

std::size_t utf8SequenceLength(unsigned char first) {
  if (first <= 0x7f) return 1;
  if ((first & 0xe0) == 0xc0) return 2;
  if ((first & 0xf0) == 0xe0) return 3;
  if ((first & 0xf8) == 0xf0) return 4;
  return 0;
}

void eraseLastUtf8Codepoint(std::string& value) {
  if (value.empty()) return;
  std::size_t index = value.size() - 1;
  while (index > 0 &&
         (static_cast<unsigned char>(value[index]) & 0xc0) == 0x80) {
    --index;
  }
  value.erase(index);
}

const char* commandStatusName(int value) {
  switch (value) {
    case 0: return "RUNNING";
    case 1: return "MISSION_DONE";
    case 2: return "ADVANCE_READY";
    default: return nullptr;
  }
}

const char* vlnStateName(int value) {
  switch (value) {
    case 0: return "INIT";
    case 1: return "WAIT_FOR_MISSION";
    case 2: return "PLAN";
    case 3: return "PUBLISH";
    case 4: return "WAIT_ACTION_FINISH";
    case 5: return "STOP";
    case 6: return "GO_ORIGIN";
    case 7: return "REPLY_MLLM";
    case 8: return "EGO_FINISH";
    default: return nullptr;
  }
}

std::string namedValue(int value, const char* (*resolver)(int)) {
  const char* name = resolver(value);
  return name == nullptr ? std::to_string(value) : std::string(name);
}

class DiffExecTerminal final {
 public:
  DiffExecTerminal(bool debug_enabled, const std::string& event_topic)
      : private_node_("~"), debug_enabled_(debug_enabled) {
    std::setlocale(LC_CTYPE, "");
    private_node_.param<std::string>(
        "request_topic", request_topic_, "/exec/input/request");
    request_pub_ = node_.advertise<quadrotor_msgs::ExecRequest>(request_topic_, 10);
    command_status_sub_ = node_.subscribe(
        "/monitor/command_status", 10,
        &DiffExecTerminal::commandStatusCallback, this);
    exec_state_sub_ = node_.subscribe(
        "/monitor/exec_state", 10, &DiffExecTerminal::execStateCallback, this);
    action_sub_ = node_.subscribe(
        "/monitor/action_in_progress", 10,
        &DiffExecTerminal::actionCallback, this);
    if_plan_sub_ = node_.subscribe(
        "/monitor/if_plan", 10, &DiffExecTerminal::ifPlanCallback, this);
    command_content_sub_ = node_.subscribe(
        "/monitor/command_content", 10,
        &DiffExecTerminal::commandContentCallback, this);
    navigation_progress_sub_ = node_.subscribe(
        "/monitor/navigation_progress", 20,
        &DiffExecTerminal::navigationProgressCallback, this);
    if (debug_enabled_) {
      point_cloud_debug_sub_ = node_.subscribe(
          "/monitor/exec_debug", 10,
          &DiffExecTerminal::pointCloudDebugCallback, this);
    }
    chat_request_pub_ = node_.advertise<std_msgs::String>("/exec/chat/request", 10);
    chat_response_sub_ = node_.subscribe(
        "/exec/chat/response", 100, &DiffExecTerminal::chatResponseCallback, this);
    task_outcome_sub_ = node_.subscribe(
        "/monitor/task_outcome", 10,
        &DiffExecTerminal::taskOutcomeCallback, this);
    px4_state_sub_ = node_.subscribe(
        "/px4ctrl/state", 20, &DiffExecTerminal::px4StateCallback, this);
    mavros_state_sub_ = node_.subscribe(
        "/mavros/state", 20, &DiffExecTerminal::mavrosStateCallback, this);
    rc_sub_ = node_.subscribe(
        "/mavros/rc/in", 20, &DiffExecTerminal::rcCallback, this);
    task_event_sub_ = node_.subscribe(
        event_topic, 50, &DiffExecTerminal::taskEventCallback, this);
    status_timer_ = node_.createWallTimer(
        ros::WallDuration(0.1), &DiffExecTerminal::statusTick, this);
    initializeInteractiveInput();
  }

  ~DiffExecTerminal() { restoreInteractiveInput(); }

  bool waitForMonitor(double timeout_seconds = 3.0) const {
    const ros::WallTime deadline =
        ros::WallTime::now() + ros::WallDuration(std::max(0.0, timeout_seconds));
    while (ros::ok() && ros::WallTime::now() < deadline) {
      {
        std::lock_guard<std::mutex> guard(lock_);
        if (monitorReadyLocked()) return true;
      }
      ros::WallDuration(0.05).sleep();
    }
    std::lock_guard<std::mutex> guard(lock_);
    return monitorReadyLocked();
  }

  bool initializeFromMonitor() {
    bool busy = false;
    std::string phase;
    {
      std::lock_guard<std::mutex> guard(lock_);
      updates_enabled_ = true;
      if (!monitorReadyLocked()) return false;
      busy = busyFor(reported_exec_state_, action_in_progress_, planning_in_progress_);
      phase = phaseFor(reported_exec_state_, action_in_progress_, planning_in_progress_);
      if (busy) {
        task_active_ = true;
        seen_active_ = true;
        last_phase_ = phase;
      }
    }
    if (busy) {
      emit("[恢复] 检测到当前已有任务正在运行");
      const std::string message = phaseMessage(phase);
      if (!message.empty()) emit(message);
    } else {
      emit("[状态] 当前无飞行任务，等待输入");
    }
    return true;
  }

  bool monitorAvailable() const {
    std::lock_guard<std::mutex> guard(lock_);
    return monitorHealthyLocked();
  }

  bool isBusy() const {
    std::lock_guard<std::mutex> guard(lock_);
    if (stop_allows_next_) return false;
    if (task_active_) return true;
    if (!monitorReadyLocked()) return false;
    if (!monitorHealthyLocked()) return true;
    return busyFor(reported_exec_state_, action_in_progress_, planning_in_progress_);
  }

  bool publishPrompt(Json::Value call, bool emergency) {
    if (!call.isMember("id"))
      call["id"] = "terminal/" + std::to_string(ros::WallTime::now().toNSec());
    Json::StreamWriterBuilder writer;
    writer["indentation"] = "";
    const auto prompt = Json::writeString(writer, call);
    if (request_pub_.getNumSubscribers() == 0) {
      emit("[发送失败] /exec/input/request 当前没有订阅者，请确认 Diff-Exec 导航主控已启动");
      return false;
    }

    Lifecycle previous;
    {
      std::lock_guard<std::mutex> guard(lock_);
      previous = lifecycleLocked();
      request_id_ = call["id"].isString() ? trimAsciiWhitespace(call["id"].asString()) : "";
      if (emergency) {
        task_active_ = false;
        seen_active_ = false;
        last_phase_ = "stopping";
        stop_allows_next_ = true;
      } else {
        task_active_ = true;
        seen_active_ = false;
        last_phase_ = "sent";
        stop_allows_next_ = false;
        task_outcome_ = "running";
        outcome_running_seen_ = false;
      }
    }

    try {
      quadrotor_msgs::ExecRequest message;
      message.header.stamp = ros::Time::now();
      message.header.frame_id = "world";
      message.prompt = prompt;
      request_pub_.publish(message);
    } catch (const std::exception& error) {
      {
        std::lock_guard<std::mutex> guard(lock_);
        restoreLifecycleLocked(previous);
      }
      emit(std::string("[发送失败] ROS 消息发布异常（") + error.what() +
           "），本次指令未发送");
      return false;
    }

    if (emergency) {
      emit("[急停] 已发送紧急停止请求，adapter 正在执行软制动");
      emit("[提示] 可以输入下一条指令；目标会在停稳后执行");
    } else {
      emit("[已发送] " + prompt);
    }
    return true;
  }

  bool publishChat(const std::string& question) {
    if (question.empty() || question.size() > 4096) {
      emit("[问答] 用法：/chat 用户问题，例如 /chat 当前画面中有什么（最多4096字节）");
      return false;
    }
    if (chat_request_pub_.getNumSubscribers() == 0) {
      emit("[问答失败] Diff-Exec 导航主控不支持 /chat 或尚未启动，请先更新并启动导航主控");
      return false;
    }
    std_msgs::String request;
    {
      std::lock_guard<std::mutex> guard(lock_);
      if (chat_pending_) return false;
      chat_id_ = std::max(chat_id_ + 1, ros::WallTime::now().toNSec());
      chat_pending_ = true;
      chat_received_.clear();
      chat_started_ = ros::WallTime::now();
      request.data = std::to_string(chat_id_) + "\t" + question;
    }
    try { chat_request_pub_.publish(request); }
    catch (const std::exception& error) {
      { std::lock_guard<std::mutex> guard(lock_); chat_pending_ = false; }
      emit(std::string("[问答失败] 请求发送失败：") + error.what());
      return false;
    }
    emit("[问答] 已提交问题，正在读取当前画面并等待回答");
    return true;
  }

  bool chatPending() const {
    std::lock_guard<std::mutex> guard(lock_);
    return chat_pending_;
  }

  void chatResponseCallback(const std_msgs::StringConstPtr& message) {
    const auto first = message->data.find('\t');
    const auto second = first == std::string::npos ? first : message->data.find('\t', first + 1);
    if (first == std::string::npos || second == std::string::npos) return;
    const auto status = message->data.substr(first + 1, second - first - 1);
    if (status != "ok" && status != "error" && status != "delta") return;
    std::lock_guard<std::mutex> guard(lock_);
    if (!chat_pending_ || message->data.substr(0, first) != std::to_string(chat_id_)) return;
    const auto text = message->data.substr(second + 1);
    if (status != "error" && text.compare(0, chat_received_.size(), chat_received_) == 0) {
      const auto delta = text.substr(chat_received_.size());
      if (!delta.empty()) emitChatDelta(delta, chat_received_.empty());
      chat_received_ = text;
    } else if (status == "delta") {
      return; // Duplicate/out-of-order older snapshot.
    } else {
      finishChatOutput();
      emit(std::string(status == "ok" ? "[问答完整回答] " :
          (chat_received_.empty() ? "[问答失败] " : "[问答中断，以上为部分回答] ")) + text);
    }
    if (status != "delta") {
      chat_pending_ = false;
      finishChatOutput();
    }
  }

  void expireChat() {
    bool expired = false;
    {
      std::lock_guard<std::mutex> guard(lock_);
      if (chat_pending_ && (ros::WallTime::now() - chat_started_).toSec() > 45.0) {
        chat_pending_ = false;
        expired = true;
      }
    }
    if (expired) {
      finishChatOutput();
      emit("[问答失败] 等待回答超时，已显示内容可能不完整，请检查 Diff-Exec 导航主控和模型服务后重试");
    }
  }

  void printHelp() const {
    emit(
        "  上/下方向键     回看最近10条输入，可退格修改后按回车发送\n"
        "  飞行任务         输入 diff_exec.tool_call/v1 JSON 信封\n"
        "  takeoff / landing 起飞或降落\n"
        "  /status / status 查看当前状态\n"
        "  /chat 问题       视觉问答，例如 /chat 当前画面中有什么\n"
        "  /stop            紧急停止当前任务\n"
        "  stop             与 /stop 相同\n"
        "  急停 / 紧急停止   与 /stop 相同\n"
        "  emergency stop   与 /stop 相同\n"
        "  /help / help / ? 显示帮助");
    if (managedUnitySession()) {
      emit("  /quit 或 Ctrl+C  退出一键会话并关闭自启组件。有任务时先 /stop，再 /quit。");
      return;
    }
    emit(
        "  /quit / /exit / quit / exit  退出终端，不停止无人机任务\n"
        "  Ctrl+C           退出当前终端，不停止无人机任务\n");
  }

  void printStatus() const {
    bool ready = false;
    bool task_active = false;
    bool stop_allows_next = false;
    bool action = false;
    bool plan = false;
    int command_status = 0;
    int state = 0;
    double age = -1.0;
    {
      std::lock_guard<std::mutex> guard(lock_);
      ready = monitorReadyLocked();
      task_active = task_active_;
      stop_allows_next = stop_allows_next_;
      action = action_in_progress_;
      plan = planning_in_progress_;
      command_status = command_status_;
      state = reported_exec_state_;
      if (!last_monitor_time_.isZero()) {
        age = (ros::WallTime::now() - last_monitor_time_).toSec();
      }
    }
    if (!ready) {
      emit("[状态] 尚未收到 Diff-Exec 导航主控的完整监控状态");
      return;
    }
    std::ostringstream output;
    std::string summary;
    if (stop_allows_next) {
      summary = "已发送急停，可输入下一条指令";
    } else if (task_active || isBusy()) {
      summary = "任务运行中";
    } else {
      summary = "等待指令";
    }
    output << "[状态] " << summary << "；";
    if (age > 1.0) {
      output << "监控消息可能已停止（" << age << "s 未更新）";
    } else {
      output << "监控正常";
    }
    output << "；FSM=" << namedValue(state, vlnStateName)
           << "；command=" << namedValue(command_status, commandStatusName)
           << "；action=" << (action ? "true" : "false")
           << "；if_plan=" << (plan ? "true" : "false");
    emit(output.str());
  }

  bool confirmQuit() {
    if (managedUnitySession()) {
      if (monitorAvailable() && isBusy()) {
        emit("[提示] 当前任务仍在执行，请先输入 /stop，确认停止后再 /quit。");
        return false;
      }
      return true;
    }
    if (!monitorAvailable()) {
      emit(
          "[警告] Diff-Exec 导航主控状态缺失或已停止更新；仅退出当前终端，"
          "不会向无人机发送停止命令");
      return true;
    }
    if (!isBusy()) return true;
    emit(
        "[警告] 当前任务仍在执行；退出终端不会停止无人机任务。\n"
        "如需停止，请取消退出并输入 /stop。");
    std::string answer;
    const InputReadResult result = readLine(
        "确认只退出终端并让任务继续执行？[y/N] ", answer, false);
    if (result == InputReadResult::Interrupted) return true;
    if (result != InputReadResult::Line) return false;
    std::string normalized;
    if (!normalizeControlInput(answer, normalized)) return false;
    return normalized == "y" || normalized == "yes";
  }

  void rememberCommand(const std::string& command) {
    if (command.empty()) return;
    std::lock_guard<std::mutex> guard(output_lock_);
    if (command_history_.empty() || command_history_.back() != command) {
      command_history_.push_back(command);
      if (command_history_.size() > kCommandHistoryLimit) {
        command_history_.pop_front();
      }
    }
    history_position_.reset();
    history_draft_.clear();
  }

  InputReadResult readLine(
      const std::string& prompt, std::string& line, bool allow_history = true) {
    line.clear();
    if (!interactive_input_enabled_) {
      {
        std::lock_guard<std::mutex> guard(output_lock_);
        input_prompt_ = prompt;
        input_buffer_.clear();
        input_waiting_.store(true, std::memory_order_release);
        std::cout << prompt << std::flush;
      }
      if (std::getline(std::cin, line)) {
        std::lock_guard<std::mutex> guard(output_lock_);
        input_waiting_.store(false, std::memory_order_release);
        input_prompt_.clear();
        return InputReadResult::Line;
      }
      std::lock_guard<std::mutex> guard(output_lock_);
      input_waiting_.store(false, std::memory_order_release);
      input_prompt_.clear();
      if (g_interrupt_requested.exchange(false)) {
        std::cin.clear();
        return InputReadResult::Interrupted;
      }
      return InputReadResult::EndOfInput;
    }

    {
      std::lock_guard<std::mutex> guard(output_lock_);
      input_prompt_ = prompt;
      input_buffer_.clear();
      history_enabled_ = allow_history;
      history_position_.reset();
      history_draft_.clear();
      escape_sequence_state_ = 0;
      input_waiting_.store(true, std::memory_order_release);
      redrawInputLocked();
    }

    while (ros::ok()) {
      if (g_interrupt_requested.exchange(false)) {
        std::lock_guard<std::mutex> guard(output_lock_);
        finishInputLocked(InputReadResult::Interrupted, line);
        return InputReadResult::Interrupted;
      }
      {
        std::lock_guard<std::mutex> guard(output_lock_);
        const auto buffered_result = consumePendingInputLocked(line);
        if (buffered_result.has_value()) return *buffered_result;
      }

      pollfd descriptor{};
      descriptor.fd = STDIN_FILENO;
      descriptor.events = POLLIN;
      const int poll_result = ::poll(&descriptor, 1, 100);
      if (poll_result < 0) {
        if (errno == EINTR) continue;
        std::lock_guard<std::mutex> guard(output_lock_);
        finishInputLocked(InputReadResult::EndOfInput, line);
        return InputReadResult::EndOfInput;
      }
      if (poll_result == 0) continue;
      if ((descriptor.revents & POLLIN) != 0) {
        char bytes[64];
        const ssize_t count = ::read(STDIN_FILENO, bytes, sizeof(bytes));
        if (count > 0) {
          std::lock_guard<std::mutex> guard(output_lock_);
          for (ssize_t index = 0; index < count; ++index) {
            pending_input_.push_back(
                static_cast<unsigned char>(bytes[index]));
          }
          continue;
        }
        if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
      }
      if ((descriptor.revents & (POLLHUP | POLLERR | POLLNVAL)) != 0) {
        std::lock_guard<std::mutex> guard(output_lock_);
        const InputReadResult result = input_buffer_.empty()
            ? InputReadResult::EndOfInput
            : InputReadResult::Line;
        finishInputLocked(result, line);
        return result;
      }
    }

    std::lock_guard<std::mutex> guard(output_lock_);
    finishInputLocked(InputReadResult::EndOfInput, line);
    return InputReadResult::EndOfInput;
  }

  void emit(const std::string& message) const {
    std::lock_guard<std::mutex> guard(output_lock_);
    chat_tail_.clear(); // Commit the partial line before an unrelated log.
    chat_tail_rows_ = 0;
    const bool waiting = input_waiting_.load(std::memory_order_acquire);
    if (waiting && interactive_input_enabled_) {
      std::cout << "\r\033[2K" << message << "\n";
      redrawInputLocked();
    } else {
      std::cout << "\n" << message << "\n";
      if (waiting) std::cout << input_prompt_;
      std::cout << std::flush;
    }
  }

  void finishChatOutput() const {
    std::lock_guard<std::mutex> guard(output_lock_);
    if (!interactive_input_enabled_ && chat_pipe_open_) std::cout << '\n' << std::flush;
    chat_pipe_open_ = false;
    chat_tail_.clear();
    chat_tail_rows_ = 0;
  }

  void emitChatDelta(const std::string& delta, bool first) const {
    std::lock_guard<std::mutex> guard(output_lock_);
    if (!interactive_input_enabled_) {
      if (first) std::cout << "\n[问答] ";
      std::cout << delta << std::flush;
      chat_pipe_open_ = true;
      return;
    }
    winsize size{};
    const std::size_t columns = (::ioctl(STDOUT_FILENO, TIOCGWINSZ, &size) == 0 && size.ws_col)
        ? size.ws_col : 80;
    const auto rows = [columns](const std::string& text) {
      std::vector<std::uint32_t> points;
      decodeUtf8(text, points);
      std::size_t count = 1, column = 0;
      for (const auto c : points) {
        const auto width = static_cast<std::size_t>(std::max(0, ::wcwidth(static_cast<wchar_t>(c))));
        if (width && column + width > columns) { ++count; column = 0; }
        column += width;
      }
      return count;
    };
    const bool waiting = input_waiting_.load(std::memory_order_acquire);
    const auto input_rows = waiting ? rows(input_prompt_ + input_buffer_) : 1;
    const auto up = chat_tail_rows_ + input_rows - 1;
    if (up) std::cout << "\033[" << up << 'A';
    std::cout << "\r\033[J";
    std::string text = chat_tail_ + (first ? "[问答] " : "") + delta;
    // Keep the last incomplete line above the editable prompt; the rest stays
    // in scrollback. Repaint that line on each token, without fragment newlines.
    const auto newline = text.rfind('\n');
    if (newline != std::string::npos) {
      std::cout << text.substr(0, newline + 1);
      text.erase(0, newline + 1);
    }
    chat_tail_ = text;
    chat_tail_rows_ = text.empty() ? 0 : rows(text);
    if (!text.empty()) std::cout << text << '\n';
    if (waiting) redrawInputLocked();
    else std::cout << std::flush;
  }

  bool isPriorityLandingRequest(const std::optional<diff_exec::ParsedCommand>& control) const {
    return control && control->kind == diff_exec::CommandKind::Landing;
  }

 private:
  void initializeInteractiveInput() {
    if (::isatty(STDIN_FILENO) != 1) return;
    if (::tcgetattr(STDIN_FILENO, &original_termios_) != 0) return;
    terminal_state_saved_ = true;
    interactive_input_enabled_ = enableInteractiveInputLocked();
  }

  bool enableInteractiveInputLocked() {
    if (!terminal_state_saved_) return false;
    termios mode = original_termios_;
    mode.c_lflag &= static_cast<tcflag_t>(~(ICANON | ECHO | ISIG | IEXTEN));
    mode.c_iflag &= static_cast<tcflag_t>(~(IXON | IXOFF));
    mode.c_cc[VMIN] = 0;
    mode.c_cc[VTIME] = 0;
    return ::tcsetattr(STDIN_FILENO, TCSANOW, &mode) == 0;
  }

  void restoreInteractiveInput() {
    std::lock_guard<std::mutex> guard(output_lock_);
    if (terminal_state_saved_) {
      ::tcsetattr(STDIN_FILENO, TCSANOW, &original_termios_);
    }
    interactive_input_enabled_ = false;
  }

  void redrawInputLocked() const {
    std::cout << "\r\033[2K" << input_prompt_ << input_buffer_ << std::flush;
  }

  void finishInputLocked(InputReadResult result, std::string& line) {
    chat_tail_.clear();
    chat_tail_rows_ = 0;
    if (result == InputReadResult::Line) line = input_buffer_;
    if (interactive_input_enabled_) {
      if (result == InputReadResult::Interrupted) {
        std::cout << "\r\033[2K";
      }
      std::cout << "\r\n" << std::flush;
    }
    input_waiting_.store(false, std::memory_order_release);
    input_prompt_.clear();
    input_buffer_.clear();
    history_enabled_ = false;
    history_position_.reset();
    history_draft_.clear();
    escape_sequence_state_ = 0;
  }

  void recallHistoryLocked(bool older) {
    if (!history_enabled_ || command_history_.empty()) return;
    if (older) {
      if (!history_position_) {
        history_draft_ = input_buffer_;
        history_position_ = command_history_.size() - 1;
      } else if (*history_position_ > 0) {
        --*history_position_;
      }
      input_buffer_ = command_history_[*history_position_];
    } else if (history_position_) {
      if (*history_position_ + 1 < command_history_.size()) {
        ++*history_position_;
        input_buffer_ = command_history_[*history_position_];
      } else {
        history_position_.reset();
        input_buffer_ = history_draft_;
        history_draft_.clear();
      }
    }
  }

  void suspendInteractiveInputLocked() {
    if (!interactive_input_enabled_ || !terminal_state_saved_) return;
    std::cout << "\r\033[2K" << std::flush;
    ::tcsetattr(STDIN_FILENO, TCSANOW, &original_termios_);
    interactive_input_enabled_ = false;
    ::raise(SIGSTOP);
    interactive_input_enabled_ = enableInteractiveInputLocked();
    if (interactive_input_enabled_) redrawInputLocked();
  }

  std::optional<InputReadResult> consumePendingInputLocked(
      std::string& line) {
    bool redraw = false;
    while (!pending_input_.empty()) {
      const unsigned char byte = pending_input_.front();

      if (escape_sequence_state_ == 1) {
        pending_input_.pop_front();
        escape_sequence_state_ = (byte == '[' || byte == 'O') ? 2 : 0;
        continue;
      }
      if (escape_sequence_state_ == 2) {
        pending_input_.pop_front();
        if (byte >= 0x40 && byte <= 0x7e) {
          escape_sequence_state_ = 0;
          if (byte == 'A' || byte == 'B') {
            recallHistoryLocked(byte == 'A');
            redraw = true;
          }
        }
        continue;
      }
      if (byte == 0x1b) {
        pending_input_.pop_front();
        escape_sequence_state_ = 1;
        continue;
      }
      if (byte == '\r' || byte == '\n') {
        pending_input_.pop_front();
        finishInputLocked(InputReadResult::Line, line);
        return InputReadResult::Line;
      }
      if (byte == 0x03) {
        pending_input_.pop_front();
        finishInputLocked(InputReadResult::Interrupted, line);
        return InputReadResult::Interrupted;
      }
      if (byte == 0x04) {
        pending_input_.pop_front();
        const InputReadResult result = input_buffer_.empty()
            ? InputReadResult::EndOfInput
            : InputReadResult::Line;
        finishInputLocked(result, line);
        return result;
      }
      if (byte == 0x1a) {
        pending_input_.pop_front();
        suspendInteractiveInputLocked();
        continue;
      }
      if (byte == 0x7f || byte == 0x08) {
        pending_input_.pop_front();
        eraseLastUtf8Codepoint(input_buffer_);
        redraw = true;
        continue;
      }
      if (byte < 0x20) {
        pending_input_.pop_front();
        continue;
      }

      const std::size_t length = utf8SequenceLength(byte);
      if (length == 0) {
        pending_input_.pop_front();
        continue;
      }
      if (pending_input_.size() < length) break;
      std::string character;
      character.reserve(length);
      bool valid = true;
      for (std::size_t index = 0; index < length; ++index) {
        const unsigned char part = pending_input_[index];
        if (index > 0 && (part & 0xc0) != 0x80) valid = false;
        character.push_back(static_cast<char>(part));
      }
      if (valid) {
        std::vector<std::uint32_t> decoded;
        valid = decodeUtf8(character, decoded) && decoded.size() == 1;
      }
      if (!valid) {
        pending_input_.pop_front();
        continue;
      }
      for (std::size_t index = 0; index < length; ++index) {
        pending_input_.pop_front();
      }
      input_buffer_ += character;
      redraw = true;
    }
    if (redraw) redrawInputLocked();
    return std::nullopt;
  }

  struct Lifecycle {
    bool task_active = false;
    bool seen_active = false;
    std::string last_phase;
    bool stop_allows_next = false;
    std::string request_id;
  };

  Lifecycle lifecycleLocked() const {
    return {task_active_, seen_active_, last_phase_, stop_allows_next_, request_id_};
  }

  void restoreLifecycleLocked(const Lifecycle& value) {
    task_active_ = value.task_active;
    seen_active_ = value.seen_active;
    last_phase_ = value.last_phase;
    stop_allows_next_ = value.stop_allows_next;
    request_id_ = value.request_id;
  }

  static std::string phaseFor(int state, bool action, bool plan) {
    if (action || state == kExecStateWaitActionFinish) return "executing";
    if (plan || state == kExecStatePlan || state == kExecStatePublish) {
      return "processing";
    }
    return {};
  }

  static bool busyFor(int state, bool action, bool plan) {
    return action || plan || state == kExecStatePlan ||
           state == kExecStatePublish || state == kExecStateWaitActionFinish ||
           state == kExecStateEgoFinish;
  }

  static std::string phaseMessage(const std::string& phase) {
    if (phase == "processing") return "[处理中] 正在进行感知、推理或目标规划";
    if (phase == "executing") return "[执行中] 飞行目标已下发，等待无人机完成";
    return {};
  }

  static bool freshLocked(
      const ros::WallTime& received,
      const ros::WallTime& now,
      double timeout = kControlStateTimeoutSeconds) {
    return !received.isZero() && (now - received).toSec() <= timeout;
  }

  bool rcAutonomySwitchesReadyLocked() const {
    return rc_channels_.size() >= 6 &&
        rc_channels_[4] >= 1800 && rc_channels_[5] >= 1800;
  }

  bool rcSticksCenteredLocked() const {
    if (rc_channels_.size() < 4) return false;
    const auto centered = [this](std::size_t index, int tolerance) {
      return std::abs(static_cast<int>(rc_channels_[index]) - 1500) <= tolerance;
    };
    return centered(0, 50) && centered(1, 50) && centered(2, 100) &&
        centered(3, 50);
  }

  bool rcReadyLocked() const {
    return rcAutonomySwitchesReadyLocked() && rcSticksCenteredLocked();
  }

  bool autonomousControlValuesReadyLocked() const {
    return mavros_connected_ && mavros_armed_ && mavros_mode_ == "OFFBOARD" &&
        px4AllowsAutonomousCommand(px4_state_) && rcReadyLocked();
  }

  bool autonomousReadyRawLocked(const ros::WallTime& now) const {
    return freshLocked(px4_state_received_, now) &&
        freshLocked(mavros_state_received_, now) &&
        freshLocked(rc_received_, now) && autonomousControlValuesReadyLocked();
  }

  bool autonomousReadyLocked(const ros::WallTime& now) const {
    return autonomousReadyRawLocked(now) && !control_ready_since_.isZero() &&
        (now - control_ready_since_).toSec() >= kControlReadyHoldSeconds;
  }

  void refreshControlReadyLocked(const ros::WallTime& now) {
    // Freshness is an admission-time check, not evidence that a real control
    // value changed. Preserve the 0.5 s ready history across harmless topic
    // scheduling jitter, and reset it only for actual unsafe state values.
    if (autonomousControlValuesReadyLocked()) {
      if (control_ready_since_.isZero()) control_ready_since_ = now;
    } else {
      control_ready_since_ = ros::WallTime{};
    }
  }

  bool monitorReadyLocked() const {
    return has_command_status_ && has_exec_state_ && has_action_ && has_if_plan_;
  }

  bool monitorHealthyLocked(double max_age = 1.0) const {
    return monitorReadyLocked() && !last_monitor_time_.isZero() &&
           (ros::WallTime::now() - last_monitor_time_).toSec() <= max_age;
  }

  void markMonitorReceivedLocked() { last_monitor_time_ = ros::WallTime::now(); }

  void commandStatusCallback(const std_msgs::Int32ConstPtr& message) {
    std::lock_guard<std::mutex> guard(lock_);
    command_status_ = message->data;
    has_command_status_ = true;
    markMonitorReceivedLocked();
  }

  void execStateCallback(const std_msgs::Int32ConstPtr& message) {
    std::lock_guard<std::mutex> guard(lock_);
    reported_exec_state_ = message->data;
    has_exec_state_ = true;
    markMonitorReceivedLocked();
  }

  void actionCallback(const std_msgs::BoolConstPtr& message) {
    std::lock_guard<std::mutex> guard(lock_);
    action_in_progress_ = message->data;
    has_action_ = true;
    markMonitorReceivedLocked();
  }

  void ifPlanCallback(const std_msgs::BoolConstPtr& message) {
    std::lock_guard<std::mutex> guard(lock_);
    planning_in_progress_ = message->data;
    has_if_plan_ = true;
    markMonitorReceivedLocked();
  }

  void commandContentCallback(const std_msgs::StringConstPtr& message) {
    std::lock_guard<std::mutex> guard(lock_);
    last_command_content_ = message->data;
    // Ignore the previous task's continuously published empty queue during
    // the short handoff between terminal publication and VLN FSM acceptance.
    if (task_active_ && message->data != "[]" && !message->data.empty()) {
      seen_active_ = true;
    }
  }

  void navigationProgressCallback(const std_msgs::StringConstPtr& message) {
    bool enabled = false;
    {
      std::lock_guard<std::mutex> guard(lock_);
      enabled = updates_enabled_;
    }
    if (enabled && !message->data.empty()) emit(message->data);
  }

  void pointCloudDebugCallback(const std_msgs::StringConstPtr& message) {
    bool enabled = false;
    {
      std::lock_guard<std::mutex> guard(lock_);
      enabled = debug_enabled_ && updates_enabled_;
    }
    if (enabled && !message->data.empty()) emit(message->data);
  }

  void taskOutcomeCallback(const std_msgs::StringConstPtr& message) {
    std::lock_guard<std::mutex> guard(lock_);
    if (!request_id_.empty()) return;
    if (message->data == "running") {
      task_outcome_ = message->data;
      if (task_active_) outcome_running_seen_ = true;
    } else if (!task_active_ || outcome_running_seen_) {
      task_outcome_ = message->data;
    }
  }

  void px4StateCallback(const quadrotor_msgs::Px4ctrlStateConstPtr& message) {
    const ros::WallTime now = ros::WallTime::now();
    std::lock_guard<std::mutex> guard(lock_);
    px4_state_ = message->state;
    px4_state_received_ = now;
    refreshControlReadyLocked(now);
  }

  void mavrosStateCallback(const mavros_msgs::StateConstPtr& message) {
    const ros::WallTime now = ros::WallTime::now();
    std::lock_guard<std::mutex> guard(lock_);
    mavros_connected_ = message->connected;
    mavros_armed_ = message->armed;
    mavros_mode_ = message->mode;
    mavros_state_received_ = now;
    refreshControlReadyLocked(now);
  }

  void rcCallback(const mavros_msgs::RCInConstPtr& message) {
    const ros::WallTime now = ros::WallTime::now();
    std::lock_guard<std::mutex> guard(lock_);
    rc_channels_ = message->channels;
    rc_received_ = now;
    refreshControlReadyLocked(now);
  }

  void taskEventCallback(const std_msgs::StringConstPtr& message) {
    Json::Value event;
    if (!readEnvelope(message->data, event) || event["schema"] != "diff_exec.task_event/v1") {
      ROS_WARN("[diff-exec-terminal] invalid task event");
      return;
    }
    if (event["status"] != "done" && event["status"] != "fail") return;
    bool stopped;
    {
      std::lock_guard<std::mutex> guard(lock_);
      if (request_id_.empty() || event["request_id"] != request_id_) return;
      request_id_.clear();
      task_outcome_ = event["outcome"].asString();
      stopped = stop_allows_next_ && event["status"] == "done";
      stop_allows_next_ = task_active_ = seen_active_ = outcome_running_seen_ = false;
    }
    emit(stopped ? "[急停完成] 软制动已完成" : event["outcome"].asString());
  }

  void statusTick(const ros::WallTimerEvent&) {
    expireChat();
    std::vector<std::string> messages;
    {
      std::lock_guard<std::mutex> guard(lock_);
      if (!updates_enabled_ || !monitorReadyLocked()) return;
      const std::string phase =
          phaseFor(reported_exec_state_, action_in_progress_, planning_in_progress_);
      const bool busy = busyFor(reported_exec_state_, action_in_progress_, planning_in_progress_);
      if (!task_active_ && !stop_allows_next_ && busy && task_outcome_ == "running") {
        outcome_running_seen_ = true;
        task_active_ = true;
        seen_active_ = true;
        last_phase_.clear();
        messages.emplace_back("[恢复] 检测到当前已有任务正在运行");
      }
      if (task_active_ && !phase.empty()) {
        seen_active_ = true;
        if (phase != last_phase_) {
          last_phase_ = phase;
          const std::string message = phaseMessage(phase);
          if (!message.empty()) messages.push_back(message);
        }
      }
      const bool has_final_outcome = outcome_running_seen_ &&
          !task_outcome_.empty() && task_outcome_ != "running" &&
          task_outcome_ != "idle";
      const bool completed = task_active_ && request_id_.empty() && has_final_outcome &&
          command_status_ == kCommandStatusMissionDone &&
          !action_in_progress_ && !busy;
      if (completed) {
        task_active_ = false;
        seen_active_ = false;
        last_phase_ = "completed";
        stop_allows_next_ = false;
        messages.emplace_back(task_outcome_);
        outcome_running_seen_ = false;
      }
    }
    for (const auto& message : messages) emit(message);
  }

  ros::NodeHandle node_;
  ros::NodeHandle private_node_;
  ros::Publisher request_pub_;
  ros::Subscriber command_status_sub_;
  ros::Subscriber exec_state_sub_;
  ros::Subscriber action_sub_;
  ros::Subscriber if_plan_sub_;
  ros::Subscriber command_content_sub_;
  ros::Subscriber navigation_progress_sub_;
  ros::Subscriber point_cloud_debug_sub_;
  ros::Subscriber task_outcome_sub_;
  ros::Subscriber px4_state_sub_;
  ros::Subscriber mavros_state_sub_;
  ros::Subscriber rc_sub_;
  ros::Subscriber task_event_sub_;
  ros::WallTimer status_timer_;
  std::string request_topic_;

  mutable std::mutex lock_;
  mutable std::mutex output_lock_;
  int command_status_ = 0;
  int reported_exec_state_ = 0;
  bool action_in_progress_ = false;
  bool planning_in_progress_ = false;
  bool has_command_status_ = false;
  ros::Publisher chat_request_pub_;
  ros::Subscriber chat_response_sub_;
  bool chat_pending_ = false;
  std::uint64_t chat_id_ = 0;
  ros::WallTime chat_started_;
  std::string chat_received_;
  mutable std::string chat_tail_;
  mutable std::size_t chat_tail_rows_ = 0;
  mutable bool chat_pipe_open_ = false;
  bool has_exec_state_ = false;
  bool has_action_ = false;
  bool has_if_plan_ = false;
  ros::WallTime last_monitor_time_;
  std::string last_command_content_;
  bool task_active_ = false;
  bool seen_active_ = false;
  std::string last_phase_;
  bool debug_enabled_ = false;
  bool updates_enabled_ = false;
  bool stop_allows_next_ = false;
  std::string task_outcome_ = "idle";
  bool outcome_running_seen_ = false;
  int px4_state_ = 0;
  ros::WallTime px4_state_received_;
  bool mavros_connected_ = false;
  bool mavros_armed_ = false;
  std::string mavros_mode_;
  ros::WallTime mavros_state_received_;
  std::vector<std::uint16_t> rc_channels_;
  ros::WallTime rc_received_;
  ros::WallTime control_ready_since_;
  std::string request_id_;
  termios original_termios_{};
  bool terminal_state_saved_ = false;
  bool interactive_input_enabled_ = false;
  std::string input_prompt_;
  std::string input_buffer_;
  std::deque<std::string> command_history_;
  std::optional<std::size_t> history_position_;
  std::string history_draft_;
  bool history_enabled_ = false;
  std::deque<unsigned char> pending_input_;
  int escape_sequence_state_ = 0;
  mutable std::atomic<bool> input_waiting_{false};
};

}  // namespace

int main(int argc, char** argv) {
  const char* event_topic = std::getenv("COPAW_EXEC_TASK_EVENT_TOPIC");
  if (event_topic && !*event_topic) {
    std::cerr << "COPAW_EXEC_TASK_EVENT_TOPIC must not be empty\n";
    return 2;
  }
  bool debug_enabled = false;
  for (int index = 1; index < argc; ++index) {
    if (std::string(argv[index]) == "--debug") debug_enabled = true;
  }
  ros::init(
      argc, argv, "diff_exec_terminal",
      ros::init_options::AnonymousName | ros::init_options::NoSigintHandler);
  struct sigaction interrupt_action {};
  interrupt_action.sa_handler = terminalSignalHandler;
  ::sigemptyset(&interrupt_action.sa_mask);
  interrupt_action.sa_flags = 0;
  ::sigaction(SIGINT, &interrupt_action, nullptr);
  DiffExecTerminal terminal(debug_enabled, event_topic ? event_topic : "/monitor/task_event");
  ros::AsyncSpinner spinner(2);
  spinner.start();

  std::cout << "Diff-Exec Terminal\n"
            << "输入 /help 查看帮助；上/下方向键回看最近10条输入，普通指令按回车后发送。\n";
  if (debug_enabled) {
    std::cout << "[调试] 点云定位诊断已开启；仅增加日志，不改变飞行动作。\n";
  }
  std::cout << std::flush;
  if (!terminal.waitForMonitor()) {
    terminal.emit(
        "[警告] 尚未收到完整监控状态。为避免覆盖未知任务，普通指令暂不可发送。");
  }
  terminal.initializeFromMonitor();

  const std::set<std::string> help_inputs = {"/help", "help", "?"};
  const std::set<std::string> status_inputs = {"/status", "status"};
  const std::set<std::string> quit_inputs = {"/quit", "/exit", "quit", "exit"};
  const std::set<std::string> stop_inputs = {
      "/stop", "stop", "急停", "紧急停止", "emergency stop", "emergency-stop"};

  while (ros::ok()) {
    std::string command;
    const InputReadResult input_result = terminal.readLine("Diff-Exec> ", command);
    if (input_result == InputReadResult::Interrupted) {
      terminal.emit(
          managedUnitySession() ? "[退出] 一键会话将清理本次启动的组件" : "[退出] 收到 Ctrl+C；仅退出当前终端，不停止无人机任务");
      break;
    }
    if (input_result == InputReadResult::EndOfInput) {
      terminal.emit(managedUnitySession() ? "[退出] 输入已关闭，一键会话将清理自启组件" : "[退出] 输入已关闭；不会停止正在执行的无人机任务");
      break;
    }
    command = trimAsciiWhitespace(command);
    if (command.empty()) continue;
    std::string normalized;
    if (!normalizeControlInput(command, normalized)) {
      terminal.emit("[输入无效] 检测到损坏或不可编码的 UTF-8 字符，请重新输入。");
      continue;
    }
    terminal.rememberCommand(command);
    const auto chat_question = parseChatInput(command);
    if (help_inputs.count(normalized) != 0) {
      terminal.printHelp();
    } else if (status_inputs.count(normalized) != 0) {
      terminal.printStatus();
    } else if (quit_inputs.count(normalized) != 0) {
      if (terminal.confirmQuit()) break;
    } else if (stop_inputs.count(normalized) != 0) {
      terminal.publishPrompt(controlRequest("emergency-stop"), true);
    } else if (chat_question) {
      terminal.expireChat();
      if (terminal.chatPending()) terminal.emit("[问答] 已有问题正在处理，请等待回答");
      else terminal.publishChat(*chat_question);
    } else if (!command.empty() && command[0] == '/') {
      terminal.emit("[输入无效] 未知终端命令，请输入 /help 查看终端操作");
    } else {
      Json::Value call;
      const auto control = diff_exec::parse_native_operator_command(command);
      if (control) {
        call = controlRequest(control->name);
      } else if (!readEnvelope(command, call) || call["schema"] != "diff_exec.tool_call/v1") {
        terminal.emit("[输入无效] 请输入 diff_exec.tool_call/v1 JSON、起降或急停指令");
        continue;
      }
      const bool priority_landing = terminal.isPriorityLandingRequest(control) ||
          call.get("control", "") == "landing";
      if (call.get("control", "") == "emergency-stop") {
        terminal.publishPrompt(call, true);
      } else if (terminal.chatPending() && !priority_landing) {
        terminal.emit("[拒绝] 视觉问答正在处理，请等待回答后再提交飞行任务；急停和降落仍可使用");
      } else if (!terminal.monitorAvailable()) {
        terminal.emit(
            "[拒绝] Diff-Exec 导航主控状态缺失或已停止更新，无法确认当前是否有任务正在执行");
      } else if (terminal.isBusy() && !priority_landing) {
        terminal.emit("[拒绝] 当前任务仍在执行；如需停止，请先输入 /stop");
      } else {
        // Semantic interpretation and telemetry admission belong to the VLN FSM for v1 arguments.
        terminal.publishPrompt(call, false);
      }
    }
  }

  spinner.stop();
  ros::shutdown();
  if (managedUnitySession()) {
    std::cout << "交互结束，正在退出一键仿真会话。" << std::endl;
    return 0;
  }
  std::cout << "Diff-Exec Terminal 已退出；Diff-Exec 导航主控和当前飞行任务不受影响。\n"
            << std::flush;
  return 0;
}
