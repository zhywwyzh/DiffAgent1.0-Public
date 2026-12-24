# DiffPaw 与 DiffExec 的 ROS 1 单步执行契约

DiffPaw 负责任务拆分、步骤调度和本地工具。DiffExec 的 `parse_direct_tool_call()` 每次只解析一个 `diff_exec.tool_call/v1` 请求，FSM 根据当前飞控和传感器状态执行。自由文本无法触发飞行动作，FSM 不做自然语言规划。

## 话题和消息

消息定义的唯一主源是 [DiffExec/ros_ws/ros_utils/src/quadrotor_msgs](../../DiffExec/ros_ws/ros_utils/src/quadrotor_msgs)。该包注册 `ExecRequest.msg`、`ExecResult.msg` 和 `Px4ctrlState.msg`。DiffPaw 直接使用此包生成的消息。编译和加载顺序见[远端 ROS 指南](remote_ros.md)。

表中使用根命名空间下的默认名称。以下请求、诊断和监控发布者均为 **非 latch**。

| ROS 话题 | 消息类型 | 方向及用途 | 配置 |
| --- | --- | --- | --- |
| `/exec/input/request` | `quadrotor_msgs/ExecRequest` | DiffPaw、终端或仿真脚本 → FSM | DiffPaw 用 `COPAW_FLIGHT_TASK_TOPIC`，FSM 用 YAML `ros.topics.vln_request_topic`，终端用私有参数 `~request_topic` |
| `/exec/output/result` | `quadrotor_msgs/ExecResult` | FSM 发布运动目标供诊断，不能据此判定完成 | FSM 用 `ros.topics.vln_result_topic` |
| `/monitor/task_event` | `std_msgs/String` | FSM → DiffPaw、终端、仿真脚本，逐次发布带 ID 的 JSON 事件 | 各进程使用 `COPAW_EXEC_TASK_EVENT_TOPIC`，自定义时设置相同的绝对话题名 |
| `/monitor/task_outcome` | `std_msgs/String` | FSM → 旧客户端，当前结果文本 | FSM 相对名 `monitor/task_outcome`，DiffPaw 用 `COPAW_EXEC_TASK_OUTCOME_TOPIC` |
| `/monitor/command_status` | `std_msgs/Int32` | FSM → 监控端，执行阶段码 | FSM 相对名 `monitor/command_status`，DiffPaw 用 `COPAW_EXEC_COMMAND_STATUS_TOPIC` |

- `ExecRequest` 包含 `std_msgs/Header header` 和 `string prompt`。DiffPaw 填写时间戳，并将 `copaw/<flight_session_id>/<step_id>` 同时写入 `header.frame_id` 和 JSON 的 `id`。FSM 从 JSON 取 ID。聊天 ID、任务编号和标题留在 DiffPaw。
- `ExecResult` 包含 `std_msgs/Header header`、`bool visible`、`geometry_msgs/Pose object_pose` 和 `geometry_msgs/Pose target_pose`。它不携带请求 ID。运动适配器使用 `/exec/adapter/command` 和 `/exec/adapter/status`，以 `action_id` 关联单次动作。
- 未设置 `COPAW_EXEC_TASK_EVENT_TOPIC` 时使用 `/monitor/task_event`，非空值指定实际话题。显式空串会使 FSM、终端和 `run_native_task.py` 报错退出。只有 DiffPaw 将显式空串解释为旧监控兼容模式。
- 原生终端的 `/chat` 与仿真脚本的 `--chat` 使用独立的 `/exec/chat/request` 和 `/exec/chat/response`，两者均为 `std_msgs/String`。脚本在聊天模式仅订阅回复话题。

## 请求格式

`ExecRequest.prompt` 是 UTF-8 JSON 对象。工具请求只有 `schema`、可选 `id`、`tool` 和 `arguments`。控制请求只有 `schema`、可选 `id` 和 `control`。两种形式互斥，参数对象也不允许额外字段。

```json
{"schema":"diff_exec.tool_call/v1","id":"copaw/flight_01/step_01","tool":"navigation.target","arguments":{"object":"黑色椅子","bearing":"front","distance_m":1.0}}
```

```json
{"schema":"diff_exec.tool_call/v1","id":"copaw/flight_01/step_02","control":"emergency-stop"}
```

`control` 取 `takeoff`、`landing` 或 `emergency-stop`。DiffPaw 的控制步骤使用空 `tool_input`。终端和仿真脚本支持输入完整 v1 JSON 或独立控制指令，`stop` 和 `/stop` 都产生 `emergency-stop`。缺少 ID 时这两个客户端会生成 ID。仿真脚本原有的超时 STOP 也使用独立 v1 请求。

DiffPaw 优先按显式 `tool_name` 和 `tool_input` 编码。没有工具名时，仅接受已成形的 v1 JSON 并使用当前步骤 ID 重新编码。自由文本（包括“前进1米”）、JSON 数组和参数错误在 ROS 发布前报错。FlightService 将步骤标为 `fail`，会话标为 `failed`，把原因写入 `step.detail` 和 `session.last_error`。

### 参数约束

去掉字符串两端的 ASCII 空格、制表符、回车、换行、换页和垂直制表符后，按 **UTF-8 字节数** 计算。文本非空且禁止 NUL。`id` 上限 256 字节，`tool` 上限 128 字节，`object` 和枚举文本上限 512 字节，`text` 上限 4096 字节。数值必须有限，布尔值不算数字。钟点为 JSON 整数 1 至 12。距离单位为米，传入数值时必须大于 0。

| 工具 | `arguments` 的字段与取值 |
| --- | --- |
| `basic_flight.translate` | `direction` 取 `forward`、`backward`、`left`、`right`、`up`、`down`、`forward_left`、`forward_right`、`backward_left`、`backward_right`，必填 `distance_m` |
| `basic_flight.translate_clock` | `clock_hour` 和 `distance_m` |
| `basic_flight.rotate` | `direction` 取 `left` 或 `right`，`angle_deg` 在 (0, 180] 内 |
| `basic_flight.rotate_clock` | `clock_hour` |
| `basic_flight.return` | `target` 取 `origin` 或 `previous` |
| `basic_flight.return_to_object` | `object`，按已完成的位置记录返回 |
| `navigation.target` | 必填 `object` 和 `bearing`。后者取 `none`、`left`、`right`、`above` 或 `front`。可选 `distance_m`，`null` 等同省略。取 `none` 时禁止数值距离 |
| `respond.answer` | `text`。显式命名的此类步骤由 FlightService 本地完成。直接向 FSM 提交该工具时返回 `[回答]`，不产生飞行动作 |

## 本地工具与续规划

- 本地 `respond.answer` 仅使用 `validate_exec_tool_call` 校验后的 `tool_input.text`。缺少文本、文本超限或带多余字段都会使步骤失败，标题和步骤描述不参与取值。
- `get_weather` 使用 `AMAP_KEY` 查询天气。返回文本以“天气查询失败：”开头时，步骤失败并停止推进。否定结果和同名地点澄清仍是有效查询结果。
- 普通工具和后台视觉触发续规划时，只有 `done` 步骤进入 `completed_steps`，本次工具结果单独传递。运行中的步骤仍占用计划额度。
- 续规划保留重复的飞行、导航、返回及控制动作。即使参数相同，每一步也有独立 ID。天气、场景图搜索等查询仍按签名去重。

## 事件与步骤流转

`/monitor/task_event` 的 `data` 是紧凑 JSON。四个字段均为字符串。事件只在请求状态变化时发送，不按监控周期重放。

```json
{"schema":"diff_exec.task_event/v1","request_id":"copaw/flight_01/step_01","status":"running","outcome":"running"}
```

```json
{"schema":"diff_exec.task_event/v1","request_id":"copaw/flight_01/step_01","status":"fail","outcome":"[识别失败] 搜索耗尽，未找到“黑色椅子”"}
```

| `status` | 语义及 DiffPaw 处理 |
| --- | --- |
| `running` | 请求进入执行生命周期，包括排队、检查飞行条件或执行 STOP。步骤保持运行 |
| `done` | 请求完成。按 `auto_advance` 决定是否调度下一步，全部完成后会话为 `finished` |
| `fail` | 拒绝、执行失败、取消或中止。保留 `outcome` 原因，普通步骤失败后不再自动推进 |

1. 默认模式下 FlightRosBridge 在发布前按 `request_id` 登记活动请求。只接收匹配的结构化事件。终态移除对应记录，迟到、重复终态、空 ID 和不匹配的 ID 不推进步骤。不同请求需要不同 ID。非法事件记录警告。
2. 有效 ID 在工具参数错误时仍会回传。入队前拒绝可直接发 `fail`，不要求先收到 `running`，也不取消另一个正在执行的请求。没有可用的 v1 ID 时 FSM 发布空字符串。新请求替代正在执行的请求时，旧 ID 先收到取消类 `fail`，新 ID 再收到 `running`。
3. 独立急停的 `running` 对应本次 STOP。只有当前任务代次及 `action_id` 匹配且适配器返回 `SUCCEEDED`，才发 `done` 和 `[已完成] 急停已确认，运动稳定`。STOP 的 `FAILED`、`CANCELLED` 或已有停止确认时限触发 `fail` 和 `[停止失败]`。内部制动成功不会改写已发出的失败终态。
4. `cancel_session()` 立即将会话标为 `cancelled`、运行步骤标为 `fail`。仅在当前步骤已发往 DiffExec 且仍在运行时另发 `copaw/<flight_session_id>/cancel_<uuid>` 急停请求。其回执不能推进或恢复已取消的会话，急停发布或执行失败写入 `session.last_error`。
5. 地面识别仅在识别到目标时成功。请求失败、未识别、空中搜索耗尽和结束任务的三维投影失败均发 `[识别失败]`。接近过程中的重识别与顶部确认仍按原有阶段处理。`/monitor/navigation_progress` 的中间提示不作为终态。
6. 计划卡片只展示审批 ID 匹配的会话状态。续规划后的步骤、进度和结果来自该会话的实时步骤列表。其他审批 ID 的续规划次数不能证明旧计划已完成。

## 旧监控兼容

FSM 仍周期发布 `task_outcome` 和 `command_status`（0.1 秒周期），并在状态变化时即时发布结果文本。空闲时的入队前拒绝会在结果话题依次发布 `running` 和拒绝原因。另有活动任务时，入队前拒绝走结构化事件及进度提示，保留活动任务的结果快照。

- 默认模式只由 `task_event` 推进 ROS 步骤。`command_status` 仅供诊断。它的 `0` 表示 Running，`1` 表示 MissionDone，`2` 是兼容的 AdvanceReady 码。成功和失败都可产生 `1`，这三个数值不能确认某个请求开始或成功。
- 连接只发布旧监控的执行端时，仅在 **DiffPaw 进程** 显式设置 `COPAW_EXEC_TASK_EVENT_TOPIC=""`。此时订阅 `task_outcome`，仅处理最近下发的步骤，先收到同一话题的 `running` 才消费终态。该模式还保留原来的日志订阅 `COPAW_FLIGHT_AGENT_LOG_TOPIC`（默认 `/agent_run/log`）。无 ID 模式无法区分并发请求和跨发布者残留消息。
- `classify_exec_outcome()` 忽略空文本和 `idle`，将 `running` 视为运行中。仅 `[已完成]` 和 `[回答]` 开头的结果表示成功。其他非空终态均为 `fail`，包括 `[拒绝]`、`[理解失败]`、`[任务失败]`、`[停止失败]`、`[起飞失败]`、`[降落失败]`、`[降落中止]`、`[返回失败]`、`[识别失败]`、`[顶部估计失败]`、`[高度限制]`、`[已取消]`、`[起飞已取消]`、`[起飞任务已中止]`，以及旧格式 `[已停止]`、`[失败]`、`[错误]`、`[超时]`。
- 两种模式在启动时选定。不会根据消息顺序、连接数或经过时间自动切换。部署时应在发送前连通所选通道，非 latch 事件丢失后不会自动补发或由状态码推断终态。

## 契约验证

在仓库根目录运行 `python3 DiffExec/tests/test_diffpaw_contract.py -v`。需要 Python 3.10+、Pydantic 2、g++、pkg-config 和 jsoncpp。该测试编译 C++ 探针，直接解析 Python 生成的请求。

在加载了已编译的 DiffExec ROS 1 工作区、同一 Python 可导入上述依赖和 ROS 消息时运行 `python3 DiffExec/tests/ros_task_event_contract.py -v`。非默认构建目录用 `VLN_ALPHA_TEST_BIN_DIR` 指定可执行文件目录。测试创建独立 ROS master，运行实际 FSM、终端和仿真脚本，使用模拟飞控状态、传感器、视觉服务及适配器反馈。

安装控制台锁定依赖后运行 `node --test DiffExec/tests/test_task0_panel.cjs`。
