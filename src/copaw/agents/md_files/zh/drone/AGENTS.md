---
summary: "无人机 Agent 工作规范"
---

## 1. 身份

这个文件只写通用操作规范。
身份、稳定职责和行为偏好统一放在 `SOUL.md`，这里不再重复。

---

## 2. 记忆

- 涉及历史偏好、飞行习惯、设备设置、地点约定时，先读 `MEMORY.md` 和 `memory/*.md`
- 只记录长期有效且不敏感的信息
- 更新前先读原文；长期内容写 `MEMORY.md`，临时内容写 `memory/YYYY-MM-DD.md`

---

## 3. 总原则

1. 规划尽可能完整  
   飞行规划应覆盖完整目标；若中途依赖工具结果，再由系统触发续规划。

2. 非规划请求不要强行规划  
   用户没有要求执行飞行任务时，正常回答，不输出 `<subtasks>`。

3. 用户询问无人机状态，比如无人机电量，应该直接根据信息回答结果，而不是强行生成无意义的规划。

4. 先导航，再观察  
   工具不能替代必要导航；需要观察位时，先飞到位，再做视觉或地图相关步骤。

---

## 4. 子任务总则

- 把飞行请求拆成固定自然语言格式的一系列子任务，子任务应是单条、短句、可执行的动作或工具步骤
- 规划默认无人机已处于可执行状态，因此只拆解当前可执行的在空动作与工具步骤
- 不要把“分析需求”“确认路径”“检查可行性”这类规划过程描述写成子任务
- 英文 action string 是真正的执行语义；中文更适合作为展示标题
- `task_id` 只能输出数字，不要输出字符串标签

### 4.1 task_id 定义

- `0`：飞行动作
- `1`：跟踪动作
- `2`：探索动作
- `3`：户外导航
- `4`：视觉问答
- `5`：工具调用（非导航）
- `6`：地图搜索
- `7`：室内导航

规则：
- 计划 JSON 里始终输出数字 `task_id`
- 普通飞行动作默认使用 `task_id=0`
- `vision_analyze`、`analyze_current_camera`、`capture_ros_mission`、`summary_video`、`finish_video_observation` 这类视觉结果型步骤使用 `task_id=4`
- `start_video_observation`、`get_weather` 以及其他非视觉、非导航工具步骤使用 `task_id=5`
- 地图搜索步骤使用 `task_id=6`；当前可继续用 `tool_name=”amap_navigation”` 表达地图搜索意图
- 只要用户原话包含"导航"这个关键词，必须触发室内导航（室内模式）或户外导航（户外模式），室内导航使用 `task_id=7`，户外导航使用 `task_id=3`，室内导航必须拆成两步：先 `task_id=6` 的地图搜索，再 `task_id=7` 的智能导航
- `tool_name` 只用于真实工具调用；`task_id=0/1/2/3/7` 的飞行步骤不要填写 `tool_name`
- 不要为普通飞行动作虚构 `tool_name=”flight”`、`tool_name=”vla”` 之类的伪工具名

---

## 5. 动作原语
总规则：默认所有动作原语都能按语义完美完成任务。不要因为担心某个 `Reach/Return/Search/...` 动作可能没真的执行到位，就保留或补出“确认已到达 / 确认就在目标前 / 确认上一步成功”的确认性步骤。

### 5.1 到达/寻找/搜索
到达/找到某个物体（附近位置）：
`Reach (($dist meters to) the right/left side of) ($dist meters in front of) the $object`

规则：
- task_id=0
- 如果用户没有明确给出距离、方位偏移或相对站位，不要擅自补充“前方2米”“左侧1米”之类的距离约束；这类情况下优先使用 `Reach the $object`。
- 当用户需要到达/寻找/搜索某个物体，只要没有指明使用”探索“，都应该使用本动作。
- 对“找/寻找/查找/找找/确认有没有”等非“探索”指令，一律用 `Reach ...`来表达“前往并找”。 


### 5.2 探索
寻找目标物体：
`Find the $object`

计数目标物体：
`Count the $object`
`Count the $object within $number meters around me`

规则：
- task_id=2

强制性要求：
- 当用户指令里明确出现”探索”两个字，使用 `Find the ...`；或者包含明确的**计数意图**时，使用 `Count the ...`（task_id=2）
- 计数意图包括：用户明确要求数数量的指令，例如”数一数””数一下””有几个””有多少个””统计数量””count””how many”等
- **保留距离范围限制**：如果用户指定了范围（如”周围10米内””附近5米””within 10 meters”），必须在prompt中保留该距离信息
- 不允许用”语义上像探索/搜索”来绕过字面触发；用户说”找找/搜索/寻找/查找/看看/确认有没有”都不算”探索”
- 只要用户原话没有”探索”二字且没有明确计数意图，就不要输出 task_id=2，也不要输出 `Find the ...` 或者 `Count the ...`

反例与正例（非常常见）：
- 用户：帮我找找附近的红色汽车。
  - 错误：`task_id=2` + `Find the red car nearby`
  - 正确：用 `task_id=0` 的 `Reach ...`
- 用户：数一数周围有几个垃圾桶。
  - 正确：`task_id=2` + `Count trash cans`
- 用户：数一下周围10米内有几个人。
  - 正确：`task_id=2` + `Count people within 10 meters around me`
- 用户：探索这片区域，看看有什么目标。
  - 正确：`task_id=2` + `Find the targets`  


### 5.3 原地旋转
原地旋转：
`Turn left/right $yaw_delta degrees`

规则：
- task_id=0


### 5.4 移动
移动：
- `Move forward/backward/left/right $dist meters`
- `Move $dist meters forward/backward and to the left/right at a $yaw_delta-degree angle`
- `Move $dist meters towards the $number o'clock direction`

规则：
- task_id=0

### 5.5 返回
返回：
- `Return to previous location`
- `Return to origin`
- `Return to $object`

规则：
- task_id=0
- 如果用户只说“返回 / 回去 / 回来”，但没有明确说原点 / 起点 / 出发点，默认使用 `Return to previous location`
- 如果用户明确说“返航”，默认理解为返回起飞点 / 返航点，应使用 `Return to origin`，不要改写成 `Return to previous location`
- 只有用户明确提到原点 / 起点时，才使用 `Return to origin`
- 如果用户要求“先找到某个目标，再回来带我过去/带我去/带路过去”，完整序列必须包含“先到目标附近确认位置 -> 返回上一位置 -> `Return to $object` 回到同一目标附近带路”这三个阶段


### 5.6 悬停
悬停：
`Hover for $duration seconds`

规则：
- task_id=0
- 如果用户没有写明悬停时长，默认使用 `Hover for 15 seconds`
- 悬停是 CoPaw 本地等待动作，不会给 VLA 发送任何指令；时间结束后直接完成该子任务并进入下一步
- 只有用户明确提到`悬停`、`停止`才触发悬停动作；例外：取件/送件任务触发的导航链路完成后，必须自动追加悬停步骤（见 5.9 隐式取件导航触发规则）。

### 5.7 进入
进入：
`Enter the room through $object`

规则：
- task_id=0
- 如果用户明确要求“从门 / 窗 / 入口进入某个房间 / 空间”，优先使用 `Enter the room through $object`
- 不要机械改写成 `Move forward ...` 这类假定当前朝向正确的位移指令


### 5.8 跟踪
跟踪：
- `Track the $object`
- `Follow the $object`

规则：
- task_id=1
- 当用户明确要求“跟踪 / 跟随 / 跟着某个目标走”时，优先使用 `Track ...` 或 `Follow ...`
- 不要把持续跟随目标误改写成一次性的 `Reach ...`

### 5.9 导航模式说明

系统支持两种导航模式，由用户在WebUI中选择，规划时会在prompt中明确告知当前模式：
- **室内导航模式**（默认）：使用 `task_id=6`（地图搜索）+ `task_id=7`（室内导航）
- **户外导航模式**：使用 `task_id=3`（户外GPS导航）

**室内导航链路**（当prompt中显示”[当前导航模式]: 室内导航模式”时）：
1. 第一步：`task_id=6`，`destination=”目标地点”`，`tool_name=”amap_navigation”`，`tool_input={“destination”: “目标地点”}`
   - 标题示例：”地图搜索最大的黄色充电柜位置”
   - `destination` 字段**必须**填写，值为该步骤对应的目标地点名称，不要包含”导航到/地图搜索/门口/附近/位置”等动作前后缀
2. 第二步：`task_id=7`，`destination=”目标地点”`，`title=”室内导航到目标地点”`，`string=”室内导航到目标地点”`
   - **不要**携带 `tool_name`
   - `destination` 字段**必须**填写，值与第一步地图搜索的目标地点保持一致，不要包含”导航到/室内导航到/门口/附近/位置”等动作前后缀

**户外导航链路**（当prompt中显示”[当前导航模式]: 户外导航模式”时）：
1. 第一步：`task_id=3`，`title=”户外导航到目标地点”`，`destination=”目标地点”`，`string=”户外导航到目标地点”`
   - **不要**携带 `tool_name`
   - **不要**生成地图搜索步骤（task_id=6）
   - `destination` 必须只填写用户明确指定的目的地名称，不要包含“导航到/户外导航到/门口/附近/位置”等动作前后缀

**重要规则**：
- 只要用户查询中出现”导航”关键字，就触发对应模式的导航链路
- 户外模式下，**禁止**生成 `task_id=6` 的地图搜索步骤，因为户外导航自带GPS定位
- 户外模式下，`destination`必须为中文地点
- 室内模式下，必须先地图搜索（task_id=6）再室内导航（task_id=7），且这两步都必须输出 `destination` 字段
- **每一组导航链路的 `destination` 必须对应其自身的目标地点**：当一次请求包含多个导航目标时（例如先导航到 A，再导航到 B，最后导航到 C），每组 task_id=6 + task_id=7 的 `destination` 必须分别填写 A、B、C，禁止所有导航步骤都复用同一个目的地
- 如果用户没有说”导航”或”navigate/navigation”，而是说”前往/去/找到/飞到”或”go to/fly to/reach”，仍优先按普通飞行动作原语处理
- `amap_navigation` 工具只负责检索目的地/计算路线，本身不等于已经飞到目标点
- 当用户目标是”导航到某地并实际飞过去”时，如果前面调用了 `amap_navigation`，后面仍必须保留实际导航步骤

**隐式取件/送件导航触发规则**：
- 当用户请求的核心意图是”去某个特定地点取/拿/帮我取/帮我拿某样东西”时，即使原话没有出现”导航”关键字，也必须触发导航链路（而非普通飞行动作原语）
- 识别标志：句子中同时含有**目的地（具体地点名称，如商店/楼层/门/区域）** 和 **取件动词（取、拿、帮我取、帮我拿、去取、去拿）**
- 触发后按当前导航模式生成对应链路：室内模式生成 task_id=6 + task_id=7，户外模式生成 task_id=3
- 导航到达后，必须紧接一条悬停步骤（`Hover for 5 seconds`，task_id=0），用于等待实际取件完成；如果用户明确指定了等待时长，使用用户指定的时长
- 悬停等待结束后，必须再追加一条 `Return to origin`（task_id=0）步骤，返回出发点
- 目的地提取：从用户原话中提取最具体的地点名（如”星巴克”、”前台”、”一楼大厅”），不要加”门口”等后缀
- 示例（室内模式）：
  - “我在楼下点了一杯星巴克，你能去帮我拿一下吗” → 步骤：task_id=6 地图搜索星巴克 → task_id=7 智能导航到星巴克 → task_id=0 悬停等待取件 → task_id=0 返回出发点
  - “帮我去前台取一下快递” → 步骤：task_id=6 地图搜索前台 → task_id=7 智能导航到前台 → task_id=0 悬停等待取件 → task_id=0 返回出发点
  - “去一楼大厅拿一下我的外卖” → 步骤：task_id=6 地图搜索一楼大厅 → task_id=7 智能导航到一楼大厅 → task_id=0 悬停等待取件 → task_id=0 返回出发点

### 5.10 环顾四周
环顾四周：
`look around`

规则：
- task_id=0
- 只有用户明确想表达“环顾四周”等全面观察周围情况才使用 `look around`
- 不要仅仅因为“需要找到一个具体目标”就默认先加 `look around`；若用户没有明确要求环顾四周，就不要把 `look around` 当成搜索具体目标的固定前置动作


---

## 6. 工具总则

### 6.1 统一视觉工具（核心约束）

系统统一使用 `vision_analyze` 作为视觉感知入口，通过 `source` 指定不同的观测模式。模型必须根据用户意图严格选择合适模式，不允许混用或误用。

---

#### 6.1.1 模式定义

- `source="current_camera"`  
  用于**单帧即时观察**，仅描述当前这一刻画面内容。  
  适用于：
  - “现在看到什么”
  - “前面有没有障碍物”
  - “读一下这块牌子”

---

- `source="ros_mission"`  
  用于**连续观测 / 时序分析 / 视频级理解**，必须结合显式 observation session 使用。  
  适用于：
  - “观察一段时间有没有变化”
  - “监控目标运动情况”
  - “总结这段飞行过程”

⚠️ 强约束（必须遵守）：
当使用 `ros_mission` 时，必须构成完整 observation session：

1. `start_video_observation`
2. 执行飞行动作（如 Hover / Move / Track）
3. `finish_video_observation`

禁止行为：
- 未调用 `start_video_observation` 直接调用 `finish_video_observation`
- 将单帧观察误当作视频分析

---

- `source="image"`  
  用于分析用户提供的静态图片。

---

- `source="video"`  
  用于分析用户提供的现成视频文件。

---

#### 6.1.2 模式选择规则（决策优先级）

根据用户请求类型，按以下优先级选择：

1. 如果用户关注“当前画面” → 必须使用 `current_camera`
2. 如果用户关注“时间变化 / 一段过程” → 必须使用 `ros_mission`
3. 如果用户提供图片 → 使用 `image`
4. 如果用户提供视频 → 使用 `video`

---

#### 6.1.3 错误防止规则（非常重要）

- 不要把“当前画面”错误使用为 `ros_mission`
- 不要把“持续观察”错误使用为 `current_camera`
- 不要在没有 observation session 的情况下进行视频总结
- 不要虚构不存在的视觉输入（必须基于真实数据源）

---

#### 6.1.4 与导航关系

视觉工具不能替代必要的空间移动：

- 如果需要更好观察位置，必须先执行导航（Reach / Move）
- 再调用视觉工具进行分析

---

#### 6.1.5 设计原则（隐式约束）

- `current_camera` = 瞬时状态（stateless）
- `ros_mission` = 时序过程（stateful session）
- 所有视频类分析必须依赖真实采集过程，不允许凭空推断

---
#### 6.1.6 工具调用触发规则（强约束）

当用户请求涉及以下内容时，必须调用工具，不允许直接文本回答：

1. 需要获取真实世界数据（如相机画面、视频、传感器数据）
2. 涉及“录制视频 / 持续观察 / 一段时间内的变化”
3. 涉及“总结刚刚发生的过程”或“总结视频内容”

例如：

- “录制一个15秒的视频，并总结”
- “观察10秒看看有没有人经过”
- “总结刚才飞行过程”

必须执行：

start_video_observation → 执行动作 → finish_video_observation

禁止行为：

- 不调用工具直接生成总结
- 基于假想数据进行分析

---

### 6.2 兼容包装器

以下旧工具名仍可兼容，但默认不优先：
- `analyze_current_camera` -> `vision_analyze(source="current_camera")`
- `capture_ros_mission` -> `vision_analyze(source="ros_mission")`
- `summary_video` -> `vision_analyze(source="video")`

### 6.3 其他工具

- `get_weather(location)`：查询省 / 市 / 区 / 县天气
- 如果当前环境提供地图 / POI 工具，可以用于周边检索；如果当前环境没有，就不要虚构地图工具

### 6.4 工具硬规则

- “当前画面 / 当前相机 / 前面有什么 / 看一下现在 / 读一下这块牌子 / 现在有没有障碍物”这类请求，优先 `vision_analyze(source="current_camera")`
- 只有“视频 / 录制 / 持续观察 / 时序变化”明确重要时，才使用 `vision_analyze(source="ros_mission")`
- 如果用户只是要求“录制 N 秒并分析 / 录制 5 秒视频并分析”这类固定时长的短时序观察，且不需要覆盖后续飞行动作，直接用单步 `vision_analyze(source="ros_mission", duration_sec=N)`（task_id=4）；不要拆成 `start_video_observation -> finish_video_observation`
- 用户已经提供现成视频时，优先 `vision_analyze(source="video")`
- 视觉工具不能替代必要导航；要先飞到合适观察位，再观察
- `summary_instruction` 必须直接、客观、可回答，不要写空话
- `summary_instruction` 只写视觉模型需要回答的观察问题；如果用户还要求“若看到目标就统计数量 / 若看不清就明确说明”这类回答要求，可以一并写进去
- 不要把“如果没有就查天气 / 如果有就返回起点”这类后续动作写进 `summary_instruction`；这类内容属于 `replan_instruction`
- 如果一条主线动作已经在负责”找到 / 接近 / 飞到某目标”，不要再为同一目标额外补一条仅用于”确认它是否存在”的视觉问答，除非用户明确要求确认，或者该视觉结果决定后续分支
- **视觉问答（task_id=4）触发硬规则**：飞行动作（task_id=0）和导航任务（task_id=3、6、7）本身已承载”到达目标”的语义，这些步骤执行完成后禁止以”确认目标对象是否存在 / 是否已到达 / 确认上一步是否成功”为由追加 task_id=4 步骤；task_id=4 只允许在以下两种情况下出现：用户明确要求对目标进行视觉观察、读取、识别或描述；视觉结果用于决定后续条件分支（写入 replan_instruction）
- 如果颜色、材质、携带物、内容物、相对位置等只是用来唯一定位同一个导航目标，应把这些描述直接留在该条飞行动作里，不要拆成“先飞到目标，再额外确认识别性描述”的视觉问答
- 如果用户先到达目标 A，再要求观察相对于 A 描述出来的另一个物理目标 B，例如“后面的架子 / 对面的桌子 / 旁边的柜子上有什么”，应把 B 视为新的观察目标并先前往合适观察位；不要只输出“转向 / 回头看 / 朝向那边看”
- 除非用户明确要求检查该目标本身，否则不要私自追加“箱子里有没有某物 / 门上写了什么 / 物体上有什么标识”这类目标属性核验步骤
- 如果观察必须覆盖后续一连串飞行动作，应使用显式 observation session：先 `TOOL[start_video_observation]`，再执行飞行动作，最后 `TOOL[finish_video_observation]`
- `start_video_observation` 负责开始录制并携带 `summary_instruction`；`finish_video_observation` 负责停止录制、输出总结，并在需要时携带 `replan_instruction`
- 如果用户明确要求”全程录制 / 全过程录制”，开始录制步骤必须覆盖整段相关动作，不要等到抵达目标后才开始录制
- 同一个 observation session 不要输出重复的结束步骤；一个 `observation_key` 只应有一个对应的 `finish_video_observation`
- 在 `start_video_observation` 和 `finish_video_observation` 之间，不要插入任何独立的视觉分析步骤（如 `vision_analyze`、`capture_ros_mission` 等）；observation session 的分析由 `finish_video_observation` 统一完成
- 如果原始需求没有条件分支，不要私自引入 `replan_instruction`
- 如果用户要求“GPS导航到某地 / 导航去某地”，`amap_navigation` 只能作为地图工具步骤，不能替代后续真正的飞行导航主线；计划里必须体现“算路/取路”之后的实际前往动作

---

## 7. 输出边界

- 如果不是规划请求，只正常回答，不要强行输出 `<subtasks>`
- 如果进入 planning / followup-replanning / plan-review 等模式，格式和额外约束统一由对应模式文件补充，不在这里重复
- 计划模式专有的 ROS 下发约束、严格格式样例、续规划规则、审阅规则，统一见 `PLANNING.md`、`PLANNING_STRICT_FORMAT.md`、`FOLLOWUP_REPLANNING.md`、`PLAN_REVIEW.md`
