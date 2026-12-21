# CoPaw ROS AgentPrompt Interface

CoPaw 的 flight ROS 发布端现在使用 `quadrotor_msgs/AgentPrompt`：

```text
std_msgs/Header header
uint8[] task_id
string prompt
```

当前 CoPaw 按单步发布。
每个 flight step 会被转换成一条 `AgentPrompt`：

- `header.stamp`: 发布时刻
- `header.seq`: CoPaw 本地自增序号
- `header.frame_id`: `copaw/<flight_session_id>/<step_id>`，用于保留 CoPaw 侧关联信息
- `task_id`: 单元素数组，按任务类型映射成 ROS `uint8`
- `prompt`: 当前步骤的自然语言指令（或与端侧约定的文本载荷）

示例：

```text
任务：探索出口并带人过去
1. task_id=[2], prompt="Find the exit"
2. task_id=[0], prompt="返回上一位置"
3. task_id=[0], prompt="导航到出口"
```

## task_id 映射（与端侧 `TASK_ID` 对齐）

- `VLA -> 0`
- `Tracking -> 1`
- `Exploration -> 2`
- `Navigation / GPS_NAV -> 3`（途径点 JSON 等，由端侧 `GPS_NAV` 消费；CoPaw 侧 `get_ros_task_wire_id` 当前不发布 `3`）
- `MAP_SEARCH（场景图检索）-> 6`
- `SMART_NAVIGATION（场景图智能导航）-> 7`

说明：`6` / `7` 与 VLA_Diff 中 `SceneNavMixin` / `TASK_ID.MAP_SEARCH` / `TASK_ID.SMART_NAVIGATION` 一致，用于场景图导航链路；规划里若仍出现 `amap_navigation` 等工具名，会在 CoPaw 内归一化为 `task_id=6` 且无本地工具执行，直接下发 `AgentPrompt`。

## 各 task_id 支持的功能

`VLA (0)`：

- 导航到目标
- 原地旋转
- 平移移动
- 返回上一位置 / 起点 / 指定目标
- 急停
- 起飞 / 降落

`Tracking (1)`：

- 开始跟踪指定目标
- 持续跟随当前目标
- 停止跟踪并保持悬停

`Exploration (2)`：

- 寻找/搜索目标物体（如 `Find the exit`、`Search the exit`）
- 纯环境探索（如 `Explore the environment`）

`Navigation (3)`（端侧）：

- GPS / 途径点类导航；`prompt` 可为 JSON 途径点列表：`[{ "position": [lng, lat], "bearing": deg, "distance": m }, ...]`（具体以端侧 `GPS_NAV` 为准）

`MAP_SEARCH (6)`（端侧 SceneNav）：

- 场景图检索与对象匹配；`prompt` 为自然语言检索描述（可含「检索目标」等，由端侧消费）

`SMART_NAVIGATION (7)`（端侧 SceneNav）：

- 场景图引导的飞行导航，通常与 `6` 串联使用

注意：

- `Hover for ... seconds` / `保持悬停...秒` 属于 CoPaw 本地等待步骤，不会转换成 `AgentPrompt` 下发给 VLA。
- 若端侧未同步支持某一 `task_id`，`agent_run.py` 会拒绝未知 ID；请与 `copow_agent_skill` / VLA_Diff 版本对齐。
- CoPaw 现在默认发布到 `agent_prompt`；如果现场 topic 名不同，再通过 `COPAW_FLIGHT_TASK_TOPIC` 覆盖。
