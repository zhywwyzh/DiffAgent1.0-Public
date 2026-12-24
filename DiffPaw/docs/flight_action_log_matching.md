# DiffPaw 飞行步骤、请求与回执匹配

排查单步执行时，先从 DiffPaw 的发送记录中取出 JSON `id`，再查同一 `request_id` 的任务事件。默认配置下，只有匹配的结构化事件能推进已下发的 ROS 步骤。

## 一次请求如何关联到步骤

[消息包](../../DiffExec/ros_ws/ros_utils/src/quadrotor_msgs)的唯一主源是 `DiffExec/ros_ws/ros_utils/src/quadrotor_msgs`。DiffPaw 的 `FlightTaskStep` 保存整数 `task_id`、展示标题、工具名、参数和步骤状态。发布时，`FlightRosBridge` 将动作编码为 `quadrotor_msgs/ExecRequest`，发送到 `/exec/input/request`。

同一个 `copaw/<flight_session_id>/<step_id>` 写入 `header.frame_id` 和 `prompt` 内的 JSON `id`。FSM 读取 JSON 中的 ID。下面是一个步骤的 `prompt`。

```json
{"schema":"diff_exec.tool_call/v1","id":"copaw/flight_demo/step_abc","tool":"basic_flight.translate","arguments":{"direction":"forward","distance_m":1}}
```

FSM 在 `/monitor/task_event` 发布 `std_msgs/String`。以下两行分别表示运行和完成事件的 `data`。

```jsonl
{"schema":"diff_exec.task_event/v1","request_id":"copaw/flight_demo/step_abc","status":"running","outcome":"running"}
{"schema":"diff_exec.task_event/v1","request_id":"copaw/flight_demo/step_abc","status":"done","outcome":"[已完成] 前进"}
```

1. [ros_bridge.py](../src/copaw/flight/ros_bridge.py) 在发布前登记请求。事件回调按 `request_id` 查找原始会话和步骤。第一次收到 `done` 或 `fail` 就移除登记。重复终态和未登记的 ID 不推进步骤。
2. [service.py](../src/copaw/flight/service.py) 将 `outcome` 写入 `step.detail`。成功后按 `auto_advance` 推进。失败时保留 `session.last_error` 并停止推进。请求可能在进入执行前被拒绝，首个事件就可能是 `fail`。
3. 取消时，只有已下发且仍在运行的步骤需要独立急停请求。急停 ID 使用 `copaw/<flight_session_id>/cancel_<uuid>`，回执不会把已取消的会话改成已完成。

## 区分日志、诊断和任务状态

| 数据来源 | 用途 |
| --- | --- |
| `DiffPaw/data/logs/rostopic_publish.jsonl` | 默认在发布前记录 `topic`、`header`、`prompt` 和内部 `envelope`。可用 `COPAW_AGENT_PROMPT_LOG_ENABLED`、`COPAW_AGENT_PROMPT_LOG_FILE` 控制。写入记录只说明尝试发送过请求 |
| `/monitor/task_event` | 默认回执。根据请求 ID 区分重复动作、不同会话和独立急停 |
| `/monitor/command_status` | 执行阶段，无法区分某个请求成功或失败 |
| `/exec/output/result` | `quadrotor_msgs/ExecResult` 中的可见性和位姿，未携带请求 ID |

`COPAW_EXEC_TASK_EVENT_TOPIC` 未设置时使用 `/monitor/task_event`。自定义时在通信双方设置相同的非空话题名。FSM、终端和 `run_native_task.py` 遇到显式空串会报错退出。

仅在 DiffPaw 将该变量显式设为空串时，桥接器才订阅旧的 `/monitor/task_outcome` 和 `/agent_run/log`。前者只跟踪最近一次下发，收到 `running` 后才消费结果文本。旧日志由 `FlightTaskLogEntry` 解析 `frame_id` 和状态，`origin`、`origin-update` 过程记录不推进步骤。旧监控不能可靠区分并发请求。

## 本地工具与计划卡片

DiffPaw 在本地处理天气查询和显式 `respond.answer` 步骤。天气查询失败或回答参数校验失败时，步骤标记为 `fail`，失败原因写入 `step.detail` 和 `session.last_error`。

普通工具和后台视觉触发续规划时，`completed_steps` 只包含 `done` 步骤。重复的位移、转向、目标导航、返回和控制动作分别执行，查询工具继续按签名去重。

[执行计划卡片](../console/src/pages/Chat/ExecutionPlanCard/index.tsx) 按审批 ID 匹配会话。匹配后直接使用实时步骤的顺序、标题、参数、状态和数量。原生飞行工具和起飞、降落、急停归入飞行动作。审批 ID 不匹配时保留原计划及审批信息，不推断执行结果。

完整参数和事件定义见[单步执行契约](ros_agent_prompt_interface.md)。
