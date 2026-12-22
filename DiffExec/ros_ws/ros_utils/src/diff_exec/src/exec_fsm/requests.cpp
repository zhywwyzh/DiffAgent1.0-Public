#include "diff_exec/exec_fsm/state_machine.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <exception>
#include <utility>

namespace diff_exec::ros1 {

void DiffExecFsm::rejectIncomingRequest(
    const std::string& request_id, const std::string& reason) {
  {
    std::lock_guard<std::mutex> guard(lock_);
    // Rejection before admission does not replace an unrelated live request.
    publishTaskEventLocked(request_id, "fail", reason);
    if (!active_request_id_) {
      command_status_ = kCommandStatusMissionDone;
      task_outcome_ = reason;
      publishOutcomeLocked("running");
      publishOutcomeLocked(reason);
    }
  }
  publishNavigationProgress(reason);
  ROS_WARN("[diff-exec-fsm] rejected request: %s", reason.c_str());
}

void DiffExecFsm::requestCallback(const quadrotor_msgs::ExecRequestConstPtr& message) {
  ROS_INFO("[diff-exec-fsm] New ExecRequest received: %s", message->prompt.c_str());
  std::optional<diff_exec::TextCommandPlan> plan;
  std::string request_id;
  bool control = false;
  try {
    plan = diff_exec::parse_direct_tool_call(message->prompt, &control, &request_id);
  } catch (const std::exception& error) {
    ROS_WARN("[diff-exec-fsm] rejected invalid direct tool call: %s", error.what());
    return rejectIncomingRequest(request_id, "[理解失败] 工具调用格式或参数无效，未执行动作");
  }
  if (!plan)
    return rejectIncomingRequest(request_id,
        "[拒绝] diff-exec 仅接受 Agent 的结构化 tool-use 指令 (diff_exec.tool_call/v1)");
  if (control && plan->commands.front().kind == CommandKind::EmergencyStop)
    return enterEmergencyStop(plan->request_id);

  const bool landing = control && plan->commands.front().kind == CommandKind::Landing;
  bool rejected_for_chat;
  {
    std::lock_guard<std::mutex> guard(lock_);
    rejected_for_chat = chat_busy_ && !landing;
    if (!rejected_for_chat) {
      const bool needs_stop = action_.has_value() || pending_completion_.has_value() ||
          flight_operation_ != FlightOperation::None || fsm_state_ == FsmState::WaitStop || soft_stop_active_;
      ++task_generation_;
      commands_.clear();
      action_.reset();
      resetTaskRuntimeLocked();
      planning_ = true;
      beginTaskLocked(plan->request_id, "[已取消] 当前任务已被新请求替代");
      pending_text_request_ = std::move(*plan);
      changeFsmStateLocked({FsmState::TextQueued}, StopUpdate::Keep, MonitorUpdate::Plan);
      if (needs_stop) requestStopLocked();
    }
  }
  if (rejected_for_chat)
    return rejectIncomingRequest(request_id,
        "[拒绝] 视觉问答正在处理，请等待回答后再提交飞行任务；急停和降落仍可使用");
  publishNavigationProgress(control
                                ? "[理解指令] 已接收控制指令，正在检查执行条件"
                                : "[理解指令] 已接收结构化工具调用，正在校验执行条件");
}

void DiffExecFsm::acceptToolPlan(const diff_exec::TextCommandPlan& plan, int generation) {
  if (!plan.answer.empty()) {
    {
      std::lock_guard<std::mutex> guard(lock_);
      if (generation != task_generation_) return;
      planning_ = false;
      const auto base = baseStateLocked();
      changeFsmStateLocked({base}, StopUpdate::Keep,
                           base == FsmState::Idle ? MonitorUpdate::WaitMission : MonitorUpdate::Init);
      finishTaskLocked(true, "[回答] " + plan.answer);
    }
    publishNavigationProgress("[回答] " + plan.answer);
    return;
  }
  const auto& parsed = plan.commands;
  const bool begins_with_takeoff = parsed.front().kind == diff_exec::CommandKind::Takeoff;
  const bool landing_only = parsed.size() == 1 && parsed.front().kind == diff_exec::CommandKind::Landing;
  const bool all_ground_targets = std::all_of(parsed.begin(), parsed.end(), [](const auto& command) {
    return command.kind == diff_exec::CommandKind::Search;
  });
  bool ground_perception_only = false;
  std::string rejection;
  {
    // Evaluate flight admission using the current telemetry after any STOP.
    std::lock_guard<std::mutex> guard(lock_);
    if (generation != task_generation_) return;
    rejection = incomingRequestRejectionLocked(begins_with_takeoff, landing_only,
                                             all_ground_targets, ground_perception_only);
    if (rejection.empty()) {
      resetTaskRuntimeLocked();
      commands_.assign(parsed.begin(), parsed.end());
      action_.reset();
      const auto next = ground_perception_only ? FsmState::GroundSearch : FsmState::WaitStart;
      changeFsmStateLocked({next}, StopUpdate::Keep, sensors_ready_.load(std::memory_order_acquire)
          ? MonitorUpdate::WaitMission : MonitorUpdate::Init);
      history_.onPlanAccepted();
      plan_not_before_ = ground_perception_only ? ros::WallTime{}
          : ros::WallTime::now() + ros::WallDuration(0.2);
      // Keep the existing full STOP handshake before starting a flight plan.
      if (!ground_perception_only) requestStopLocked();
    }
  }
  if (!rejection.empty()) return failCurrentTask(generation, rejection);
  publishNavigationProgress("[指令确认] 已通过校验");
  ROS_INFO("[diff-exec-fsm] accepted %zu native tool step(s)", parsed.size());
}

bool DiffExecFsm::runPendingTextPlan() {
  diff_exec::TextCommandPlan plan;
  int generation;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (logicalPhaseLocked().state != FsmState::TextQueued) return false;
    if (worker_busy_ || fsm_state_ == FsmState::WaitStop) return true;
    plan = std::move(*pending_text_request_);
    pending_text_request_.reset();
    generation = task_generation_;
    worker_busy_ = planning_ = true;
    changeFsmStateLocked({FsmState::TextPlanning});
  }
  try {
    acceptToolPlan(plan, generation);
  } catch (const std::exception& error) {
    ROS_WARN("[diff-exec-fsm] tool admission failed: %s", error.what());
    failCurrentTask(generation, "[任务失败] 工具调用处理异常，未发送飞行动作");
  } catch (...) {
    failCurrentTask(generation, "[任务失败] 工具调用处理发生未知异常");
  }
  {
    std::lock_guard<std::mutex> guard(lock_);
    worker_busy_ = false;
    planning_ = pending_text_request_.has_value();
  }
  return true;
}

void DiffExecFsm::publishChatResponse(const std::string& id, bool ok, const std::string& text) {
  std_msgs::String response;
  response.data = id + "\t" + (ok ? "ok" : "error") + "\t" + text;
  chat_response_publisher_.publish(response);
}

void DiffExecFsm::chatRequestCallback(const std_msgs::StringConstPtr& message) {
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

void DiffExecFsm::chatWorkerCallback(const ros::TimerEvent&) {
  std::optional<VisualQuestion> request;
  {
    std::lock_guard<std::mutex> guard(lock_);
    if (!chat_request_) return;
    request = std::move(chat_request_);
    chat_request_.reset();
  }
  diff_exec::NativeVlmAnswer result;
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

}  // namespace diff_exec::ros1
