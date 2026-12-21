# Prompt Templates Overview

这个目录存放 CoPaw 的打包 prompt 模板，按语言分为 `zh/` 和 `en/` 两套。

常见使用方式有两种：

1. 初始化或切换语言时，通过 `copy_md_files()` 把这里的模板复制到工作目录 `~/.copaw/`
2. 对 `SAFETY.md`、`PLANNING.md`、`PLAN_REVIEW.md` 这类规划专用 prompt，如果工作目录里缺失，对应的 prompt builder 会回退到这里的打包模板

`build_system_prompt_from_working_dir()` 本身主要读取工作目录中的 `AGENTS.md`、`SOUL.md`、可选的 `PROFILE.md`，并不会直接把本目录当作主系统 prompt 的默认输入源。因此，这里的文件更像“模板仓库”和“fallback 来源”。

## `zh/` 目录中的文件用途

| 文件 | 用途 | 主要加载位置 |
| --- | --- | --- |
| `AGENTS.md` | 通用行为规范、动作原语、工具使用边界、任务拆解原则 | 主系统 prompt，复制到工作目录后参与常规对话与规划 |
| `SOUL.md` | Agent 的稳定身份、职责、行为偏好 | 主系统 prompt |
| `MEMORY.md` | 长期记忆文件的使用约定，告诉 agent 什么信息应该写入 `MEMORY.md` / `memory/*.md` | 主系统 prompt 的记忆规则说明 |
| `SAFETY.md` | 安全边界与拒绝原则，供安全判定和规划前安全筛查使用 | `build_safety_prompt_from_working_dir()` |
| `SAFETY_JUDGE.md` | `flight-safety-judge` 模式的输出约束，要求只返回安全判定 JSON | `build_safety_judge_prompt_from_working_dir()` |
| `PLANNING.md` | planning-only 模式主提示，定义规划阶段的步骤编排、工具使用、ROS 下发约束 | `build_planning_mode_prompt_from_working_dir()` |
| `PLANNING_STRICT_FORMAT.md` | 计划模式的严格 JSON 输出模板与字段约束 | `build_planning_strict_format_prompt_from_working_dir()` |
| `PLAN_REVIEW.md` | 计划复核模式的规则，负责检查草稿计划是否完整、是否存在冗余或顺序错误 | `build_plan_review_prompt_from_working_dir()` |
| `FOLLOWUP_REPLANNING.md` | 工具结果触发的续规划 prompt，只规划剩余步骤 | `build_followup_replanning_prompt_from_working_dir()` |

## 为什么没有把所有工作目录文件都放在这里

下面这些文件是运行时文件，但不适合作为空白模板长期保存在本目录，所以已经移除：

| 文件 | 原因 |
| --- | --- |
| `PROFILE.md` | 这是可选的工作目录资料文件，只有用户真的需要记录个人偏好或身份信息时才有意义；空白模板没有信息量 |
| `BOOTSTRAP.md` | 这是一次性的引导触发文件，应该按需在工作目录创建，而不是作为空模板长期同步 |
| `HEARTBEAT.md` | 这是心跳/定时任务的查询文件，`copaw init` 会单独生成默认内容；保留空模板只会让初始化时多复制一个无内容文件 |

换句话说：它们仍然是系统支持的运行时文件，只是不再作为 `src/copaw/agents/md_files/<lang>/` 下的空白打包模板存在。

## 维护建议

- 修改规划逻辑时，优先同步检查 `AGENTS.md`、`PLANNING.md`、`PLANNING_STRICT_FORMAT.md`、`PLAN_REVIEW.md`
- 修改安全策略时，优先同步检查 `SAFETY.md` 和 `SAFETY_JUDGE.md`
- 如果新增语言相关模板，建议保持 `zh/` 与 `en/` 的文件集合一致，但不必为纯运行时文件保留空白占位模板
