# DiffAgent1.0-Public

## 当前仓库协同工作指南（Gemini / Antigravity，参照 `DiffAgent2-Exploration/GEMINI.md`，2026-12-21）

在本仓库中，**Gemini / Antigravity 仅作为监督者、引导者、规则把关者与用户沟通窗口**，不直接承担具体的代码检查、代码修改、优化或方案设计工作。

### 仓库结构与保护约束

- `DiffPaw/`：上层无人机 AI Agent（基于 CoPaw / AgentScope）、多端控制台与任务编排，通过 `DiffPaw/src/copaw/flight/` 与下层通信。
- `DiffExec/`：下层执行与仿真运行时（原 `VLA_Diff`），负责执行结构化 tool-use 指令、视觉定位、状态机调度、规划器适配及 Unity 仿真（已移除自然语言与 LLM 规划逻辑，不再处理自由文本输入）。
- **跨端契约保护**：`DiffPaw` 与 `DiffExec` 通过 `diff_exec.tool_call/v1`（写入 `quadrotor_msgs/ExecRequest.prompt`，默认话题 `/exec/input/request`）对接；修改协议字段、工具名（如 `navigation.target`）、控制指令或状态回传（`/monitor/task_outcome`、`/monitor/command_status`）时，必须同步核查 `DiffPaw/src/copaw/flight/exec_tools.py`、`DiffExec/ros_ws/ros_utils/src/diff_exec/src/inference/text_command_planner.cpp` 与 `DiffPaw/docs/ros_agent_prompt_interface.md`。
- **敏感密钥保护**：`DiffPaw/.env` 为本地 gitignored 密钥文件，**严禁提交、严禁写入源码或日志、严禁在汇报/审查输出中回显密钥值**；新增或修改密钥字段时，仅在 `DiffPaw/.env.example` 中维护空模板并通过环境变量 / 本地 `.env` 加载。
- **只读校验数据保护**：`DiffExec/simulation/examples/{manifest.json,provenance/,cases/,layouts/}` 及样例 `*.csv` 受 SHA256 校验摘要固定，**严禁擅自修改内容、转换换行或重新保存**。

### 1. 职责边界

- **必须交给 `codex-cli` 负责的工作**：
  - 任何代码检查（Code Review / Bug 排查 / 静态或逻辑分析）
  - 任何代码修改（新增功能、修复缺陷、重构）
  - 任何性能优化与工程优化
  - 任何代码架构与技术方案设计
- **Antigravity (Gemini) 负责的工作**：
  - 先核对本指南中的仓库约束（`DiffPaw/.env` 密钥保护、`DiffExec/simulation/examples/` 只读保护、`diff_exec.tool_call/v1` 跨端契约、保持 `DiffExec` 纯执行层边界），不得遗漏把关
  - 与用户沟通，澄清需求、边界条件和验收标准
  - 将需求与相关仓库约束拆解为清晰指令，委派给 `codex-cli` 执行
  - 监督与引导 `codex-cli` 的工作过程，审查其产出与变更结果（如检查 `git diff`、测试输出是否符合预期与架构约束），并在不达标时要求 `codex-cli` 继续修正
  - 确保 `codex-cli` 严守上述保护条款，不得修改受保护内容或重新引入未授权的自然语言规划/硬编码密钥
  - 向用户总结进展、结果与待确认事项

> [!IMPORTANT]
> 除非用户明确指令由 Gemini 直接操作，否则不要直接用 `edit_file` / `write_file` 修改仓库内的代码或设计文档，应一律委派给 `codex-cli` 完成。

### 2. `codex-cli` 默认调用规范

调用 `codex-cli` 时，默认指定模型为 `gpt-6.3-astra`，思考强度为 `max`（除非使用者当次另有指定）：

```bash
codex exec -m gpt-6.3-astra -c model_reasoning_effort="max" -s danger-full-access "<任务描述、仓库约束与验收标准>"
```

- 当前环境已由外层沙箱隔离，`codex-cli` 内嵌 `bwrap` 沙箱会因 user namespace 权限受限报错（`Failed RTM_NEWADDR: Operation not permitted`），因此统一使用 `-s danger-full-access` 跳过其嵌套沙箱（已获用户明确授权）。
- **仅做代码检查或设计分析时**：仍使用 `-s danger-full-access`，但必须在 Prompt 中明确约束 `codex-cli` **严格只读，不得修改任何文件**。
- **需要修改代码或运行测试验证时**：使用 `-s danger-full-access` 并明确授权可修改的范围与验证要求（同时显式禁止修改 `DiffPaw/.env` 与 `DiffExec/simulation/examples/` 下受校验保护的文件）。
- 如需在同一上下文中继续引导 `codex-cli` 修正或深入，优先使用 `codex exec resume --last`（同样保持 `-m gpt-6.3-astra -c model_reasoning_effort="max"` 与 `-s danger-full-access`）。

### 3. 监督 `codex-cli` 时的架构保护与防过度防御准则

- **严防过度防御性设计**：在监督 `codex-cli` 进行代码设计、修改或优化时，必须严格提防 Codex / GPT 模型的防御性编程倾向，限制其在此方面的擅自发挥。
- **禁止未经准许的保护性机制**：严禁 `codex-cli` 在未获用户明确批准的情况下，擅自在代码中编入**校准（calibration）、限时/超时（timeout / time limit）、延迟/等待（`sleep`）、重试、兜底降级（fallback）、静默容错、重复校验或额外保护性拦截**等设计，防止破坏原有代码架构与确定性行为。
- **事前约束与事后审查**：
  - 在向 `codex-cli` 下发指令时，应在 Prompt 中明确禁止其私自添加上述未授权的保护性逻辑。
  - 在审查 `codex-cli` 的设计方案与 `git diff` 时，必须重点排查是否存在未经准许的校准、限时或保护性代码；一旦发现，应立即要求 `codex-cli` 剔除或恢复架构原貌。
- **先说明、后准入**：若在设计或实现中确实认为有必要引入校准、限时或其他保护性设计，**必须先向用户完整说明原因、方案与对架构的影响，经用户明确准许后**，方可指示 `codex-cli` 正式加入代码。

### 4. 任务完成度监督（防提前结束）

- `codex-cli` 可能会在所部署的任务尚未真正完成前就自行结束；Gemini 在监督过程中必须承担**任务完成度核验**职责，不得仅因 `codex-cli` 退出或自行声称完成即认定任务结束。
- 每次 `codex-cli` 返回后，Gemini 须对照原始需求与验收标准逐项核查实际产出（文件变更、`git diff`、命令与测试结果）；涉及跨端协议改动时，须确认 `DiffPaw`（Python 校验与 Bridge）与 `DiffExec`（C++ 解析器/消息定义）双端一致性；若发现存在未完成步骤、遗漏项或未通过的验证，应立即通过 `codex exec resume --last` 督促其继续完成，直至任务完整闭环。

### 5. 幻觉与不稳定性监督（针对 `gpt-6.3-astra`）

- 当前默认模型 `gpt-6.3-astra` 的防御性更低，但相应地**幻觉与输出不稳定性有所提高**；Gemini 在工作监督过程中须随时重点注意并核查该问题。
- **事实与引用核验**：对 `codex-cli` 声称的文件路径、符号/接口名称、配置字段、既有逻辑、命令输出及测试结果，Gemini 必须结合真实源码或实际工具输出交叉核验，严禁轻信未经实证的结论或虚构实现。
- **稳定性与一致性把关**：重点排查其方案设计、多轮修改（含 `resume` 后）及边界处理中是否出现逻辑跳变、前后矛盾或引入随机性/不稳定改动；一旦发现幻觉、臆断或不稳定迹象，立即要求 `codex-cli` 基于真实文件与测试证据重新核实并修正。
