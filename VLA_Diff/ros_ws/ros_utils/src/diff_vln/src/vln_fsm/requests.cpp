#include "diff_vln/vln_fsm/state_machine.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <exception>
#include <utility>

namespace diff_vln::ros1 {

void DiffVlnFsm::rejectIncomingRequest(const std::string& reason, int generation) {
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (generation >= 0 && generation != task_generation_) return;
    ++task_generation_;
    commands_.clear();
    action_.reset();
    planning_ = false;
    resetTaskRuntimeLocked();
    command_status_ = kCommandStatusMissionDone;
    const auto base = baseStateLocked();
    changeFsmStateLocked({base}, StopUpdate::Clear,
                         base == FsmState::Idle ? MonitorUpdate::WaitMission : MonitorUpdate::Init);
    task_outcome_ = reason;
  }
  // Publish an ordered running/final pair so a terminal that has just sent
  // this request can distinguish the rejection from the previous task's
  // latched monitor value.
  std_msgs::String outcome;
  outcome.data = "running";
  task_outcome_publisher_.publish(outcome);
  outcome.data = reason;
  task_outcome_publisher_.publish(outcome);
  publishNavigationProgress(reason);
  ROS_WARN("[diff-vln-fsm] rejected request: %s", reason.c_str());
}

void DiffVlnFsm::requestCallback(const quadrotor_msgs::VlnRequestConstPtr& message) {
  std::string prompt = message->prompt;
  const auto first = prompt.find_first_not_of(" \t\r\n\f\v");
  if (first != std::string::npos) {
    const auto last = prompt.find_last_not_of(" \t\r\n\f\v");
    prompt = prompt.substr(first, last - first + 1);
  } else {
    prompt.clear();
  }
  if (prompt.empty()) {
    ROS_WARN("[diff-vln-fsm] ignored empty request");
    return;
  }
  // Keep the operator-facing request log from the Python runtime.  Logging
  // the original prompt makes it possible to
  // confirm that the terminal-to-FSM ROS handoff preserved the command.
  ROS_INFO(
      "[diff-vln-fsm] New VlnRequest received: %s",
      prompt.c_str());
  // Accept ONLY structured tool-call envelopes (`diff_vln.tool_call/v1`) from the upstream Agent.
  std::optional<diff_vln::ParsedCommand> local_control;
  std::optional<diff_vln::TextCommandPlan> direct_plan;
  bool direct_local = false;
  try {
    direct_plan = diff_vln::parse_direct_tool_call(prompt, &direct_local);
  } catch (const std::exception& error) {
    ROS_WARN("[diff-vln-fsm] rejected invalid direct tool call: %s", error.what());
    rejectIncomingRequest("[理解失败] 工具调用格式或参数无效，未执行动作");
    return;
  }
  if (!direct_plan) {
    ROS_WARN("[diff-vln-fsm] rejected non-tool-use request (expected diff_vln.tool_call/v1)");
    rejectIncomingRequest("[拒绝] diff-vln 仅接受 Agent 的结构化 tool-use 指令 (diff_vln.tool_call/v1)");
    return;
  }
  if (direct_local && direct_plan->commands.size() == 1)
    local_control = direct_plan->commands.front();
  if (local_control && local_control->kind == diff_vln::CommandKind::EmergencyStop) {
    enterEmergencyStop("agent request");
    return;
  }
  if (prompt.front() == '/') {
    ROS_WARN("[diff-vln-fsm] terminal commands such as /chat use their dedicated topic");
    return;
  }
  bool rejected_for_chat = false;
  bool preserve_task = false;
  int rejected_generation = -1;
  // Input size/encoding constraints are checked by the tool client after
  // installing the request lifecycle, so rejection can release a waiting terminal.
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (chat_busy_ && !(local_control && local_control->kind == diff_vln::CommandKind::Landing)) {
      rejected_for_chat = true;
      rejected_generation = task_generation_;
      preserve_task = !commands_.empty() || action_ || pending_completion_ || fsm_state_ == FsmState::WaitStop ||
          flight_operation_ != FlightOperation::None;
    } else {
      const bool needs_stop = action_.has_value() || pending_completion_.has_value() ||
          flight_operation_ != FlightOperation::None || fsm_state_ == FsmState::WaitStop || soft_stop_active_;
      ++task_generation_;
      commands_.clear();
      action_.reset();
      resetTaskRuntimeLocked();
      planning_ = true;
      pending_text_request_ = std::make_pair(task_generation_, prompt);
      command_status_ = kCommandStatusRunning;
      changeFsmStateLocked({FsmState::TextQueued}, StopUpdate::Keep, MonitorUpdate::Plan);
      task_outcome_ = "running";
      // Publish the lifecycle marker even if a fast answer beats the monitor timer.
      std_msgs::String outcome;
      outcome.data = "running";
      task_outcome_publisher_.publish(outcome);
      if (needs_stop) requestStopLocked();
    }
  }
  if (rejected_for_chat) {
    const std::string reason = "[拒绝] 视觉问答正在处理，请等待回答后再提交飞行任务；急停和降落仍可使用";
    if (preserve_task) publishNavigationProgress(reason);
    else rejectIncomingRequest(reason, rejected_generation);
    return;
  }
  publishNavigationProgress(local_control
                                ? "[理解指令] 已接收控制指令，正在检查执行条件"
                                : "[理解指令] 已接收结构化工具调用，正在校验执行条件");
}

void DiffVlnFsm::acceptToolPlan(
    const diff_vln::TextCommandPlan& plan, int generation, bool local_control) {
  if (plan.commands.size() > 1 || (!plan.commands.empty() && !plan.answer.empty())) {
    rejectIncomingRequest("[理解失败] 每条指令只接受一个动作，未执行拆分计划", generation);
    return;
  }
  if (!local_control && !plan.commands.empty()) {
    const auto kind = plan.commands.front().kind;
    if (kind == diff_vln::CommandKind::Takeoff ||
        kind == diff_vln::CommandKind::Landing ||
        kind == diff_vln::CommandKind::EmergencyStop) {
      rejectIncomingRequest("[理解失败] 模型无权生成起飞、降落或急停动作", generation);
      return;
    }
  }
  if (!plan.answer.empty()) {
    {
      std::lock_guard<std::mutex> guard(lock_);
      if (generation != task_generation_) return;
      planning_ = false;
      command_status_ = kCommandStatusMissionDone;
      const auto base = baseStateLocked();
      changeFsmStateLocked({base}, StopUpdate::Keep,
                           base == FsmState::Idle ? MonitorUpdate::WaitMission : MonitorUpdate::Init);
      task_outcome_ = "[回答] " + plan.answer;
    }
    publishNavigationProgress("[回答] " + plan.answer);
    return;
  }
  const auto& parsed = plan.commands;
  if (parsed.empty()) {
    rejectIncomingRequest("[理解失败] 模型未返回可执行工具计划", generation);
    return;
  }
  if (parsed.size() == 1 && parsed.front().kind == diff_vln::CommandKind::EmergencyStop) {
    enterEmergencyStop("operator STOP", generation, true);
    return;
  }
  const bool begins_with_takeoff = parsed.front().kind == diff_vln::CommandKind::Takeoff;
  const bool landing_only = parsed.size() == 1 && parsed.front().kind == diff_vln::CommandKind::Landing;
  const bool all_ground_targets = std::all_of(parsed.begin(), parsed.end(), [](const auto& command) {
    return command.kind == diff_vln::CommandKind::Search;
  });
  bool ground_perception_only = false;
  std::string rejection;
  {
    // Recheck admission against current telemetry after inference, not a pre-LLM snapshot.
    std::lock_guard<std::mutex> guard(lock_);
    if (generation != task_generation_) return;
    rejection = incomingRequestRejectionLocked(begins_with_takeoff, landing_only,
                                             all_ground_targets, ground_perception_only);
    if (rejection.empty()) {
      resetTaskRuntimeLocked();
      commands_.assign(parsed.begin(), parsed.end());
      action_.reset();
      command_status_ = kCommandStatusRunning;
      const auto next = ground_perception_only ? FsmState::GroundSearch : FsmState::WaitStart;
      changeFsmStateLocked({next}, StopUpdate::Keep, sensors_ready_.load(std::memory_order_acquire)
          ? MonitorUpdate::WaitMission : MonitorUpdate::Init);
      task_outcome_ = "running";
      history_.onPlanAccepted();
      plan_not_before_ = ground_perception_only ? ros::WallTime{}
          : ros::WallTime::now() + ros::WallDuration(0.2);
      // Keep the existing full STOP handshake before starting a flight plan.
      if (!ground_perception_only) requestStopLocked();
    }
  }
  if (!rejection.empty()) { rejectIncomingRequest(rejection, generation); return; }
  publishNavigationProgress("[指令确认] 已通过校验");
  ROS_INFO("[diff-vln-fsm] accepted %zu native tool step(s)", parsed.size());
}

bool DiffVlnFsm::runPendingTextPlan() {
  std::pair<int, std::string> request;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (logicalPhaseLocked().state != FsmState::TextQueued) return false;
    if (worker_busy_ || fsm_state_ == FsmState::WaitStop) return true;
    request = execTextQueuedLocked();
  }
  execTextPlanning(request.first, request.second);
  {
    std::lock_guard<std::mutex> guard(lock_);
    worker_busy_ = false;
    planning_ = pending_text_request_.has_value();
  }
  return true;
}

std::pair<int, std::string> DiffVlnFsm::execTextQueuedLocked() {
  auto request = std::move(*pending_text_request_);
  pending_text_request_.reset();
  worker_busy_ = planning_ = true;
  changeFsmStateLocked({FsmState::TextPlanning});
  return request;
}

void DiffVlnFsm::execTextPlanning(int generation, const std::string& prompt) {
  try {
    bool is_local_control = false;
    const auto direct_plan =
        diff_vln::parse_direct_tool_call(prompt, &is_local_control);
    if (!direct_plan) {
      rejectIncomingRequest("[拒绝] diff-vln 仅接受 Agent 的结构化 tool-use 指令 (diff_vln.tool_call/v1)", generation);
      return;
    }
    acceptToolPlan(*direct_plan, generation, is_local_control);
  } catch (const std::exception& error) {
    ROS_WARN("[diff-vln-fsm] direct tool call rejected: %s", error.what());
    rejectIncomingRequest("[理解失败] 直接工具调用参数无效，未发送飞行动作", generation);
  } catch (...) {
    rejectIncomingRequest("[理解失败] 工具调用解析异常，未发送飞行动作", generation);
  }
}

void DiffVlnFsm::publishChatResponse(const std::string& id, bool ok, const std::string& text) {
  std_msgs::String response;
  response.data = id + "\t" + (ok ? "ok" : "error") + "\t" + text;
  chat_response_publisher_.publish(response);
}

void DiffVlnFsm::chatRequestCallback(const std_msgs::StringConstPtr& message) {
  const auto delimiter = message->data.find('\t');
  if (delimiter == std::string::npos || delimiter == 0 || delimiter > 32) return;
  const auto id = message->data.substr(0, delimiter);
  if (!std::all_of(id.begin(), id.end(), [](unsigned char c) { return std::isdigit(c); })) return;
  std::string question = message->data.substr(delimiter + 1);
  const auto first = question.find_first_not_of(" \t\r\n");
  if (first == std::string::npos || question.size() > 4096) {
    publishChatResponse(id, false, "请输入1～4096字节的问题，例如 /chat 当前画面中有什么");
    return;
  }
  question = question.substr(first, question.find_last_not_of(" \t\r\n") - first + 1);
  const auto camera = base_policy_.latestCameraImage(2.0);
  std::string rejection;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (chat_busy_) rejection = "已有视觉问答正在处理，请等待回答";
    else if (!commands_.empty() || action_ || pending_completion_ || pending_text_request_ || planning_ || worker_busy_ ||
             flight_operation_ != FlightOperation::None || fsm_state_ == FsmState::WaitStop)
      rejection = "当前飞行任务正在执行，请在任务结束或停止确认后再提问";
    else if (!camera) rejection = "没有2秒内的新鲜相机图像，请检查相机";
    else {
      chat_busy_ = true;
      chat_request_ = VisualQuestion{id, std::move(question), camera->image};
    }
  }
  if (!rejection.empty()) publishChatResponse(id, false, rejection);
}

void DiffVlnFsm::chatWorkerCallback(const ros::TimerEvent&) {
  std::optional<VisualQuestion> request;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (!chat_request_) return;
    request = std::move(chat_request_);
    chat_request_.reset();
  }
  diff_vln::NativeVlmAnswer result;
  try {
    std::string partial;
    auto last_update = std::chrono::steady_clock::now() - std::chrono::seconds(1);
    result = vlm_.answer_question(request->image, request->question, 30.0,
        [&](const std::string& delta) {
          partial += delta;
          const auto now = std::chrono::steady_clock::now();
          if (now - last_update < std::chrono::milliseconds(50)) return;
          std_msgs::String response;
          // Cumulative snapshots tolerate a dropped intermediate ROS update.
          response.data = request->id + "\tdelta\t" + partial;
          chat_response_publisher_.publish(response);
          last_update = now;
        });
  }
  catch (const std::exception& error) { result.error = error.what(); }
  catch (...) { result.error = "视觉问答发生未知错误"; }
  {
    std::lock_guard<std::mutex> guard(lock_);
    chat_busy_ = false;
  }
  publishChatResponse(request->id, result.request_ok, result.request_ok ? result.answer : result.error);
}

}  // namespace diff_vln::ros1
