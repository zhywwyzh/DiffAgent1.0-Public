# CoPaw Flight Action And Agent Log Matching

这份文档说明当前 CoPaw 中：

- agent 侧 action 的字段长什么样
- 无人机侧 `/agent_run/log` 返回的 log 长什么样
- CoPaw 如何把一条 log 匹配到当前正在执行的 action
- 哪些字段只是展示或归档用途，不参与匹配

## 相关代码入口

- action / session 模型：`src/copaw/flight/models.py`
- ROS 发布与日志接收：`src/copaw/flight/ros_bridge.py`
- action 完成判定与自动推进：`src/copaw/flight/service.py`
- Web UI 执行计划卡片：`console/src/pages/Chat/ExecutionPlanCard/index.tsx`
- 无人机侧 `/agent_run/log` 发布：`../VLA_Diff/run_main/agent_runtime/recording_mixin.py`

## 1. CoPaw 侧 action 有哪些字段

CoPaw 内部一个飞行动作对应一个 `FlightTaskStep`：

```python
class FlightTaskStep(BaseModel):
    id: str
    task_id: str
    string: str
    title: str | None
    tool_name: str | None
    tool_input: dict
    status: FlightStepStatus
    detail: str | None
    started_at: str | None
    finished_at: str | None
```

字段含义：

- `id`：CoPaw 自己生成的 step id
- `task_id`：动作类型，比如 `VLA`、`Tracking`、`Exploration`
- `string`：真正发给无人机端解析执行的自然语言指令
- `title`：UI 展示标题；如果为空，默认等于 `string`
- `tool_name` / `tool_input`：工具步骤专用；普通飞行动作通常不用
- `status`：`pending`、`running`、`done` 等状态
- `detail`：动作完成后显示在 Web UI 里的日志文本
- `started_at` / `finished_at`：时间记录

### UI 当前显示哪些字段

Web UI 的执行计划卡片主要显示：

- `step.task_id`：渲染成“飞行动作”等标签
- `step.title`：作为动作标题
- `step.detail`：作为动作完成后的日志文本

注意：

- UI 显示的是 `title`
- 当前发给端侧执行的是 `string`
- 两者默认相同，但语义上不是一个字段

## 2. CoPaw 发给 ROS 的 action 长什么样

动作真正发布前，会先转换成一个 `FlightTaskEnvelope`：

```python
class FlightTaskEnvelope(BaseModel):
    flight_session_id: str
    chat_id: str
    step_id: str
    task_id: str
    string: str
    title: str
    sent_at: str
```

然后 `FlightRosBridge.publish_task()` 会把它映射成 `quadrotor_msgs/AgentPrompt`：

```text
std_msgs/Header header
uint8[] task_id
string prompt
```

当前映射关系：

- `header.seq`：CoPaw 本地自增序号
- `header.stamp`：发布时间
- `header.frame_id`：`copaw/<flight_session_id>/<step_id>`
- `task_id`：由 CoPaw 的 `task_id` 映射成 ROS 线上的 `uint8[]`
- `prompt`：等于 `FlightTaskEnvelope.string`

关键点：

- 端侧实际执行的文本是 `prompt`
- `header.frame_id` 是 CoPaw 侧的强关联标识，格式固定为 `copaw/<flight_session_id>/<step_id>`

## 3. 无人机侧 `/agent_run/log` 的消息有哪些字段

无人机侧在 VLA_Diff 中向 `/agent_run/log` 发布 `std_msgs/String`，内容是 JSON 字符串。

外层 payload 形态如下：

```json
{
  "session_tag": "20260313_183358",
  "stream": "process",
  "log_path": "/path/to/process_20260313_183358.jsonl",
  "record": {
    "timestamp": 1773398318.1967595,
    "task_type": "search-post-align",
    "task_name": null,
    "prompt": "Reach the entrance of the nearest house",
    "task_id": 0,
    "frame_id": "copaw/flight_xxx/step_xxx",
    "target_pose": null,
    "object_name": null,
    "object_pose": null,
    "offset_pose": null,
    "odom_pose": null
  },
  "seq": 4
}
```

其中：

- `session_tag`：VLA_Diff 本地日志会话标记
- `stream`：日志流类型，常见是 `process` 或 `action`
- `log_path`：VLA_Diff 端日志文件路径
- `record`：真正的动作记录
- `seq`：VLA_Diff 端发布序号

CoPaw 当前识别的 `record` 主要字段是：

- `timestamp`
- `task_type`
- `task_name`
- `prompt`
- `task_id`
- `frame_id`
- `target_pose`
- `object_name`
- `object_pose`
- `offset_pose`
- `odom_pose`

### Web UI 当前显示哪一部分 log

当前 CoPaw 会把原始 payload 中的 `record` 这一部分作为 `step.detail` 显示在 UI 里。

也就是说，UI 现在显示的是类似下面这段，而不是整个外层 payload：

```json
{
  "timestamp": 1773398318.1967595,
  "task_type": "search-post-align",
  "task_name": null,
  "prompt": "Reach the entrance of the nearest house",
  "task_id": 0,
  "frame_id": "copaw/flight_xxx/step_xxx",
  "target_pose": null,
  "object_name": null,
  "object_pose": null,
  "offset_pose": null,
  "odom_pose": null
}
```

## 4. CoPaw 收到 log 后怎么处理

`FlightRosBridge._task_log_callback()` 会先解析 `/agent_run/log` 的 JSON。

如果 payload 里存在嵌套的 `record`，CoPaw 会做一次“扁平化合并”：

1. 保留外层字段，比如 `session_tag`、`stream`、`log_path`、`seq`
2. 再用 `record` 里的同名字段覆盖到顶层
3. 最终生成一个 `FlightTaskLogEntry`

这样做的结果是：

- CoPaw 在内部既能拿到 `record.frame_id`、`record.task_id`
- 也能保留外层的 `log_path`、`session_tag`

但真正用于动作匹配的，不是所有字段。

## 5. 当前 action 和 log 的匹配逻辑

动作完成判定入口是 `FlightService.ingest_task_log()`。

整体流程：

1. ROS 回调线程收到 `/agent_run/log`
2. 解析成 `FlightTaskLogEntry`
3. 切回 CoPaw 的 asyncio 主循环
4. 先从 `frame_id` 里解析出 `flight_session_id/step_id`
5. 按 `session_id + step_id` 精确定位 CoPaw 的 running step
6. 匹配成功则把该 step 标记为 `done`
7. 如果开启自动推进，则继续发送下一步动作

### 5.1 先筛选 session

CoPaw 现在不再做“全局扫所有 executing session + prompt 去重”的匹配。

当前逻辑是：

1. 先从 `log.frame_id` 解析 `flight_session_id` 和 `step_id`
2. 用 `flight_session_id` 找到对应 session
3. 用 `step_id` 找到对应 step
4. 要求：
   - `session.status == "executing"`
   - `step.status == "running"`
5. 如果 log 里有 `task_id`，则额外做一次 task id 一致性校验

这意味着：

- 匹配主键已经从“prompt 文本”切换成了“显式 id”
- 不再依赖多个 session 之间的 prompt 去重
- prompt 即使被端侧轻微改写，也不会影响 step 关联

### 5.2 实际参与匹配的字段

当前真正参与匹配的字段是：

- `log.frame_id`，主匹配字段
- `log.task_id`，可选一致性校验字段

其中：

- `log.frame_id` 必须符合 `copaw/<flight_session_id>/<step_id>` 格式
- `log.task_id` 如果存在，则必须和 CoPaw 侧 step 的 ROS 线值一致

### 5.3 为什么不再用 prompt 匹配

原因很直接：

- prompt 可能被端侧做空白、标点、大小写归一化
- exploration/tracking 等分支可能记录的是 payload，而不是原始 prompt
- 多个 session 同时执行相似动作时，prompt 很容易歧义

相比之下，`frame_id` 天然就是 request/response correlation id。

## 6. 匹配成功后会发生什么

如果一条 log 成功匹配到某个 running step，CoPaw 会：

- 把 `session.current_step_index` 设为这个 step
- 把 `step.status` 改成 `done`
- 把 `step.finished_at` 设为 `entry.received_at`
- 把 `step.detail` 设为原始 `record` 的 JSON 文本
- 写入 CoPaw 本地 flight 日志
- 如果 `session.auto_advance == True`，自动准备并发布下一步

注意：

- 这里没有显式区分“成功动作日志”和“完成回执日志”
- 当前设计把“匹配到的 agent log”视为该 step 的 authoritative task-end signal

## 7. 哪些字段不参与匹配

下面这些字段当前不会用于把 log 关联回某个 step：

- `step.string`
- `step.title`
- `prompt`
- `detail`
- `task_type`
- `task_name`
- `session_tag`
- `stream`
- `log_path`
- `seq`

其中最容易误解的是这几个：

- `prompt`：现在只用于展示和日志分析，不再参与 step 关联
- `task_type` / `task_name`：这些更偏向端侧过程语义，不参与 CoPaw 的 step 匹配
- `header.frame_id`：不会直接从 ROS 发送消息对象里读取，但端侧会把它抄回到 `record.frame_id`，CoPaw 再用这个回传字段做匹配

## 8. `origin` 消息为什么不会触发动作完成

无人机侧在首次执行动作前，会先发一条 `origin`（以及可能的 `origin-update`）过程记录，
用于后续 `return to origin` 的目标解析。

这类记录通常在处理第一条 `AgentPrompt` 时产生，并且可能携带最近一次 `AgentPrompt.header.frame_id`
（也就是 `copaw/<flight_session_id>/<step_id>`）。

大致形态如下：

```json
{
  "timestamp": 1773315914.2110999,
  "task_type": "origin",
  "task_name": "origin",
  "prompt": "origin",
  "task_id": 0,
  "frame_id": "copaw/flight_xxx/step_xxx"
}
```

CoPaw 会显式忽略 `task_type == origin/origin-update` 的日志作为动作完成信号，因此：

- 即使该记录携带了 `frame_id`，也不会把任何 step 标记成 `done`
- 也不会触发下一步自动推进

## 9. 当前逻辑的边界和风险

当前匹配方案实现简单，但有几个明显边界：

- 它依赖端侧把 `header.frame_id` 原样回写到 log 的 `frame_id`
- 没有 `frame_id` 的日志只能归档，不能驱动 step 完成
- 如果端侧回写了错误的 `frame_id`，CoPaw 会把这条日志视为无效回执
- `origin` / `origin-update` 这类非终态日志仍然会被记录，但不会推进状态

因此，从工程健壮性看，当前方案更像：

- “显式 correlation id 匹配 + 无 frame_id 日志只归档”

而不是：

- “按自然语言内容猜测当前动作”

## 10. 一条完整链路示例

假设 CoPaw 当前 step 是：

```json
{
  "id": "step_abc",
  "task_id": "VLA",
  "string": "Reach 2 meters to the right side of the roadside trash bin",
  "title": "飞到路旁垃圾桶右侧2米处",
  "status": "running"
}
```

发布到 ROS 后，端侧收到的大致是：

```text
task_id=[0]
prompt="Reach 2 meters to the right side of the roadside trash bin"
```

无人机侧执行后返回：

```json
{
  "session_tag": "20260313_183358",
  "stream": "action",
  "log_path": "/path/to/action_20260313_183358.jsonl",
  "record": {
    "timestamp": 1773398292.155727,
    "task_type": "search",
    "task_name": null,
    "prompt": "Reach 2 meters to the right side of the roadside trash bin",
    "task_id": 0,
    "frame_id": "copaw/flight_demo/step_abc",
    "target_pose": null,
    "object_name": null,
    "object_pose": null,
    "offset_pose": null,
    "odom_pose": null
  },
  "seq": 3
}
```

CoPaw 的判定过程是：

1. 从 `record.frame_id` 解析出 `flight_demo` 和 `step_abc`
2. 找到对应的 executing session
3. 找到对应的 running step
4. `VLA -> 0`，与 `record.task_id == 0` 一致
5. 把这个 step 标记为 `done`

## 11. 当前结论

当前 CoPaw 中 action 和 agent log 的匹配逻辑可以概括为：

- UI 显示 `title` 和 `detail`
- ROS 发送 `task_id + prompt`
- 无人机回传 `/agent_run/log`
- CoPaw 优先用 `record.frame_id -> (flight_session_id, step_id)` 精确匹配 log
- 匹配成功后，直接把这条 log 作为动作完成信号

当前设计已经利用了 `header.frame_id` 这条链路。
后续如果还要继续增强健壮性，下一步更合适的是：

- 给日志再补一个显式的 `status`
- 或者单独拆出一个状态 topic，而不是继续复用日志流判定完成
