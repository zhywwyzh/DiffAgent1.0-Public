---
name: openclaw_code_workflow
description: OpenClaw 风格的代码理解、运行、调试和测试工作流。用于协调 coding-agent、tmux、debugpy、node-inspect 等编码相关 skill，完成看项目、改代码、跑测试、根据报错继续修复的闭环。
---

# openclaw_code_workflow

Use this skill when the user asks to understand, modify, debug, run, or test a code repository.

This skill coordinates the imported OpenClaw coding-related skills:

- openclaw-coding-agent
- openclaw-tmux
- openclaw-python-debugpy
- openclaw-node-inspect-debugger
- openclaw-github
- openclaw-session-logs

## Goal

Use an OpenClaw-style coding workflow inside QwenPaw:

1. Understand the repository.
2. Identify the relevant files.
3. Run the smallest useful test or reproduction command.
4. Modify the code minimally.
5. Re-run the same command.
6. Iterate until the issue is fixed or the blocker is clear.

## Workflow

### 1. Repository inspection

Before editing code:

- Inspect top-level files.
- Identify the language, framework, dependencies, source directory, and test directory.
- Check README, package files, config files, and existing tests.
- Do not edit code before understanding the relevant files.

### 2. Command execution

When running code or tests:

- Prefer the smallest relevant command first.
- Use persistent terminal sessions for long-running commands when available.
- Record the exact command.
- Inspect the real error message, not only the last line.

### 3. Debugging

For Python projects:

- Use traceback first.
- If needed, use the openclaw-python-debugpy style workflow.

For Node.js / JavaScript / TypeScript projects:

- Use stack trace first.
- If needed, use the openclaw-node-inspect-debugger style workflow.

### 4. Editing

When changing code:

- Make the smallest reasonable change.
- Preserve existing style.
- Avoid broad refactors unless requested.
- Do not change unrelated files.
- Do not delete user data.

### 5. Verification

After editing:

- Re-run the same failing command.
- If it passes, optionally run a broader related test.
- Summarize changed files, reason for changes, and verification result.

## Safety Rules

- Do not access SSH keys, browser data, wallets, private tokens, or credentials.
- Do not run destructive commands.
- Do not use curl | bash.
- Do not install dependencies unless the user agrees.
- Do not use network access unless necessary and approved.
- Keep the workflow focused on local coding, testing, and debugging.
