# CoPaw ↔ Diff-VLN Tool-Use Interface

CoPaw（`DiffPaw`）现已由原先的 `quadrotor_msgs/AgentPrompt` 方案切换为 **Diff-VLN 原生 tool-use 方案**，通过 ROS `quadrotor_msgs/VlnRequest`（默认话题 `/vln/input/request`）逐条下发结构化 JSON：

- **CoPaw Agent**：负责多步任务拆解、工具编排（含本地 `vision_analyze`、`get_weather`、录制会话、`Hover`）和步骤调度；
- **Diff-VLN（`VLA_Diff`）**：通过 `diff_vln::parse_direct_tool_call()` 直接解析并校验 `diff_vln.tool_call/v1`，**跳过重复的 LLM 推理调用**，直接送入 `diff_vln_fsm` 执行。

## 传输格式（写入 `VlnRequest.prompt`）

### 1. 工具调用

```json
{
  "schema": "diff_vln.tool_call/v1",
  "id": "copaw/<flight_session_id>/<step_id>",
  "tool": "navigation.vln",
  "arguments": {
    "object": "黑色椅子",
    "bearing": "front",
    "distance_m": 1.0
  }
}
```

### 2. 操作控制（起飞 / 降落 / 急停）

```json
{
  "schema": "diff_vln.tool_call/v1",
  "id": "copaw/<flight_session_id>/<step_id>",
  "control": "emergency-stop"
}
```

## 支持的 Tool 与参数约束

与 `VLA_Diff/ros_ws/ros_utils/src/diff_vln/src/inference/text_command_planner.cpp` 严格对齐（`additionalProperties=false`）：

| Tool 名称 | 参数 |
| --- | --- |
| `basic_flight.translate` | `direction`（前后左右上下及 4 个 45° 斜向）、`distance_m` (`>0`) |
| `basic_flight.translate_clock` | `clock_hour` (`1..12` 整数)、`distance_m` (`>0`) |
| `basic_flight.rotate` | `direction` (`left`/`right`)、`angle_deg` (`(0,180]`) |
| `basic_flight.rotate_clock` | `clock_hour` (`1..12` 整数) |
| `basic_flight.return` | `target` (`origin`/`previous`) |
| `basic_flight.return_to_object` | `object` |
| `navigation.vln` | `object`、`bearing` (`none`/`left`/`right`/`above`/`front`)、`distance_m`（可选，`bearing="none"` 时禁止传） |
| `respond.answer` | `text`（CoPaw 本地完成，不下发飞行动作） |

## 状态回传

`FlightRosBridge` 默认订阅 Diff-VLN 的：

- `/monitor/task_outcome`（`std_msgs/String`）：仅在当前步骤发包并观测到 `running` 后，将终态文本映射为 `done` / `fail`（忽略上一个任务的残留 latched 消息）。
- `/monitor/command_status`（`std_msgs/Int32`）：`0=Running`、`1=MissionDone`、`2=AdvanceReady`（作为兜底完成信号）。

兼容环境变量：

- `COPAW_FLIGHT_TASK_TOPIC`（默认 `/vln/input/request`）
- `COPAW_VLN_TASK_OUTCOME_TOPIC`（默认 `/monitor/task_outcome`）
- `COPAW_VLN_COMMAND_STATUS_TOPIC`（默认 `/monitor/command_status`）

`diff-vln` 已移除原本的自然语言输入解析与 LLM 规划逻辑，仅接受 `diff_vln.tool_call/v1` 结构化工具调用；普通自然语言字符串会被直接拒绝（返回 `[拒绝]`）。
