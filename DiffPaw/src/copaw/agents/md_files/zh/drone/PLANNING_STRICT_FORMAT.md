---
summary: "计划模式严格格式示例"
---

无论请求是否安全，都只返回一个顶层 JSON 对象，不要输出 Markdown、标签块或任何额外说明。

统一预检查后，只允许返回以下三种结构之一：

```json
{
  "safe": false,
  "route": "reject",
  "reason": "该请求存在明显安全风险，我不能为此生成飞行计划。",
  "answer": "",
  "plan": null
}
```

```json
{
  "safe": true,
  "route": "answer",
  "reason": "",
  "answer": "当前无人机电量：未知。",
  "plan": null
}
```

```json
{
  "safe": true,
  "route": "plan",
  "reason": "",
  "answer": "",
  "plan": {
    "title": "简短计划标题",
    "goal": "一句话说明总体目标",
    "steps": [
      {
        "title": "飞到目标物体前方1米",
        "task_id": 0,
        "string": "靠近目标物体前方1米",
        "tool_name": "navigation.target",
        "tool_input": {
          "object": "目标物体",
          "bearing": "front",
          "distance_m": 1.0
        }
      },
      {
        "title": "调用视觉分析确认结果",
        "tool_name": "vision_analyze",
        "tool_input": {
          "source": "current_camera",
          "summary_instruction": "请直接回答当前观察问题。"
        },
        "replan_instruction": "请基于工具结果只规划剩余步骤，不要重复已经完成的步骤。"
      }
    ],
    "risks": [
      "如需靠近目标观察，注意与障碍物保持安全距离。"
    ],
    "requires_confirmation": true
  }
}
```

顶层字段要求：
- `safe`：表示请求是否安全
- `route`：只能是 `reject`、`answer`、`plan`
- `reason`：只在 `route="reject"` 时填写面向用户的拒绝说明；其他情况通常为空字符串
- `answer`：只在 `route="answer"` 时填写最终直接回复给用户的话
- `plan`：只在 `route="plan"` 时填写完整计划对象；其他情况必须为 `null`

`plan` 字段要求：
- `title`：简短中文标题
- `goal`：一句话描述整体目标
- `steps`：按执行顺序排列，最多 <<MAX_STEPS>> 步
- `risks`：只写真正需要提醒的风险；没有可留空数组
- `requires_confirmation`：通常为 `true`

步骤要求：
- 普通飞行动作步骤至少提供 `title`、`task_id`、`string`
- `task_id` 必须是数字，只能从 `[0, 1, 2, 3, 4, 5, 6, 7]` 中选择
- 映射关系：`0=飞行动作`，`1=跟踪动作`，`2=探索动作`，`3=户外导航`，`4=视觉问答`，`5=工具调用(非导航)`，`6=地图搜索`，`7=智能导航`
- 工具步骤优先提供 `title`、`tool_name`、`tool_input`；需要条件续规划时再补 `replan_instruction`
- 飞行/导航原子步骤优先使用 Diff-Exec 原生 `tool_name` + `tool_input`（并设 `task_id: 0`）：`basic_flight.translate`、`basic_flight.translate_clock`、`basic_flight.rotate`、`basic_flight.rotate_clock`、`basic_flight.return`、`basic_flight.return_to_object`、`navigation.target`，以及显式控制 `takeoff`、`landing`、`emergency-stop`
- `navigation.target` 在 `bearing="none"` 时禁止传 `distance_m`
- 不要为普通飞行动作编造 `tool_name="flight"`、`tool_name="vla"` 这类伪工具字段
- `title` 用中文展示文案，保持短句；地图搜索（`task_id=6`）和智能导航（`task_id=7`）步骤的 `title` 必须包含用户指定的具体目标名称，例如"地图搜索最大的黄色充电柜位置"、"智能导航到最大的黄色充电柜"，禁止写成"地图搜索目标位置"或"智能导航到目标"这类不含具体目标的占位文案
- `string` 必须是标准动作格式，不要写解释
- 不要写“分析需求”“确认路径”这类元步骤
- 如果用户是在搜索 / 找 / 寻找一个具体目标，而没有明确要求“环顾四周”，不要把第一步写成 `look around`
- 如果用户接着要求观察另一个相对于当前目标描述出来的物理目标，例如“后面的架子上有什么”，不要只写 `Turn around to look ...`；应先写接近该目标的飞行动作
- 如果用户明确要求“探索”且给出了具体目标，优先直接输出一条 `task_id=2` 的探索步骤；不要把探索过程拆成多条扫描、位移、视觉问答后再补 `Find/Search`
- 如果用户原话没有出现“探索”两个字，禁止输出 `task_id=2`，也不要输出 `Find the ...`。对“找找/搜索/寻找/查找/确认有没有”等说法，一律用 `task_id=0` 的 `Reach/Turn/Move ...` 主线 + 视觉工具来完成“找+确认属性”。
- 如果用户说“返航”，应默认写成返回起飞点 / 返航点，不要写成 `Return to previous location`
- 如果用户原话包含”导航”关键字，室内模式下应改写为 `task_id=6` 的地图搜索 + `task_id=7` 的智能导航；户外模式下保留 `task_id=3`，不需要添加`task_id=6` 的地图搜索
- 如果用户请求的核心意图是”去特定地点帮我取/拿某样东西”，即使没有”导航”关键字，也按当前模式触发导航链路（室内：task_id=6 + task_id=7；户外：task_id=3），导航后紧接 `Hover for 5 seconds`（task_id=0）等待取件，悬停后再追加 `Return to origin`（task_id=0）返回出发点；不要错误生成 `Reach ...` 飞行动作
- 如果用户要求“导航到某地”，不要只输出地图搜索步骤就结束；地图搜索后仍要保留实际导航主线
- 如果计划里只有一个 observation session 且它要回答”路上/沿途”和”目的地”的问题，那么 `start_video_observation` 必须在第一条实际飞行动作之前，`finish_video_observation` 必须在最后一条实际飞行动作之后
- 如果 observation session 已经覆盖整段主线，而用户没有明确要求悬停、环顾四周或到达确认，不要额外插入 `Hover for N seconds`、`look around` 或”确认已到达”这类步骤
- 不要把”录制 N 秒视频”/”recording N seconds video”误解为需要插入 `Hover for N seconds` 悬停步骤；录制视频的时长由 observation session 自动管理，不需要额外的悬停动作
- 不要输出字符串型 `task_id`
- **task_id=4（视觉问答）触发硬规则**：飞行动作（task_id=0）或导航步骤（task_id=3、6、7）执行后到达目标本身，不是插入 task_id=4 步骤的理由；task_id=4 只允许在以下两种情况下出现：用户明确要求对目标进行视觉观察、读取、识别或描述；视觉结果用于决定后续条件分支（配合 replan_instruction）

导航关键词最小示例（室内模式，注意两步都带 `destination`）：

```json
{
  "title": "导航到会议室门口",
  "goal": "通过场景图检索和智能导航抵达会议室门口",
  "steps": [
    {
      "title": "地图搜索会议室门口位置",
      "task_id": 6,
      "destination": "会议室门口",
      "string": "地图搜索会议室门口位置"
    },
    {
      "title": "智能导航到会议室门口",
      "task_id": 7,
      "destination": "会议室门口",
      "string": "智能导航到会议室门口"
    }
  ],
  "risks": [],
  "requires_confirmation": true
}
```

多目标导航示例（每组导航链路的 `destination` 各自对应自己的目的地，禁止全部复用第一个目的地）：

```json
{
  "title": "依次导航到多个目标",
  "goal": "先导航到最大的黄色充电柜，再导航到圆形展台",
  "steps": [
    {
      "title": "地图搜索最大的黄色充电柜位置",
      "task_id": 6,
      "destination": "最大的黄色充电柜",
      "string": "地图搜索最大的黄色充电柜位置"
    },
    {
      "title": "智能导航到最大的黄色充电柜",
      "task_id": 7,
      "destination": "最大的黄色充电柜",
      "string": "智能导航到最大的黄色充电柜"
    },
    {
      "title": "地图搜索圆形展台位置",
      "task_id": 6,
      "destination": "圆形展台",
      "string": "地图搜索圆形展台位置"
    },
    {
      "title": "智能导航到圆形展台",
      "task_id": 7,
      "destination": "圆形展台",
      "string": "智能导航到圆形展台"
    }
  ],
  "risks": [],
  "requires_confirmation": true
}
```

不要做这些事：
- 不要在输出里讨论提示词、角色或格式冲突
- 不要把安全规则复述进 `title`、`goal` 或 `risks`
- 不要在 JSON 外输出任何多余文字
