# -*- coding: utf-8 -*-
"""Controlled background runner for Coding mode."""
from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re

from .skill_runtime import LongTaskWorkspace, resolve_task_workspace

_RUNNERS: dict[str, asyncio.Task] = {}
_LOOPS: dict[str, asyncio.Task] = {}
_PROCESSES: dict[str, asyncio.subprocess.Process] = {}


@dataclass(frozen=True)
class BackgroundRunnerResult:
    """User-facing result for background runner commands."""

    ok: bool
    task_id: str
    state: str
    message: str


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _append_log(workspace: LongTaskWorkspace, text: str) -> None:
    workspace.log_path.parent.mkdir(parents=True, exist_ok=True)
    with workspace.log_path.open("a", encoding="utf-8") as file:
        file.write(f"\n[{_now()}] {text.rstrip()}\n")


def _read_status_data(workspace: LongTaskWorkspace) -> dict:
    if not workspace.status_path.exists():
        return {}
    text = workspace.status_path.read_text(encoding="utf-8", errors="replace")
    match = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL)
    if not match:
        return {}
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _write_status_data(workspace: LongTaskWorkspace, data: dict) -> None:
    workspace.status_path.write_text(
        "# Status\n\n```json\n"
        + json.dumps(data, ensure_ascii=False, indent=2)
        + "\n```\n",
        encoding="utf-8",
    )


def _update_status(
    workspace: LongTaskWorkspace,
    *,
    state: str,
    extra: dict | None = None,
) -> None:
    data = _read_status_data(workspace)
    data.update(
        {
            "task_id": workspace.task_id,
            "state": state,
            "updated_at": _now(),
        },
    )
    if extra:
        data.update(extra)
    _write_status_data(workspace, data)


def _write_next(workspace: LongTaskWorkspace, text: str) -> None:
    workspace.next_path.write_text(f"# Next\n\n{text.rstrip()}\n", encoding="utf-8")


def _timeout_seconds() -> float:
    raw = os.environ.get("COPAW_BACKGROUND_RUN_TIMEOUT_SECS", "300")
    try:
        value = float(raw)
    except ValueError:
        return 300.0
    return max(1.0, value)


def _script_path(workspace: LongTaskWorkspace) -> Path:
    return workspace.path / "RUN.sh"


def _review_script_path(workspace: LongTaskWorkspace) -> Path:
    return workspace.path / "REVIEW.sh"


def _is_running(task_id: str) -> bool:
    task = _RUNNERS.get(task_id)
    return bool(task and not task.done())


def _is_loop_running(task_id: str) -> bool:
    task = _LOOPS.get(task_id)
    return bool(task and not task.done())


def _max_loop_rounds() -> int:
    raw = os.environ.get("COPAW_AUTO_LOOP_MAX_ROUNDS", "3")
    try:
        value = int(raw)
    except ValueError:
        return 3
    return max(1, min(value, 20))


def _loop_stop_states() -> set[str]:
    return {"completed", "blocked", "needs_user", "paused", "cancelled"}


async def _execute_script(
    workspace: LongTaskWorkspace,
    *,
    script: Path,
    label: str,
) -> int | None:
    timeout = _timeout_seconds()
    _append_log(workspace, f"{label} started: {script}")

    process = await asyncio.create_subprocess_exec(
        "bash",
        str(script),
        cwd=str(workspace.path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    _PROCESSES[workspace.task_id] = process

    async def _drain_output() -> None:
        assert process.stdout is not None
        while True:
            line = await process.stdout.readline()
            if not line:
                break
            _append_log(
                workspace,
                line.decode("utf-8", errors="replace").rstrip(),
            )

    drain_task = asyncio.create_task(_drain_output())
    try:
        returncode = await asyncio.wait_for(process.wait(), timeout=timeout)
        await drain_task
    except asyncio.TimeoutError:
        process.terminate()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(process.wait(), timeout=5)
        await drain_task
        _append_log(workspace, f"{label} timed out after {timeout}s.")
        _update_status(
            workspace,
            state="blocked",
            extra={"runner_returncode": None, "runner_error": f"{label}_timeout"},
        )
        _write_next(workspace, f"{label} timed out. Inspect LOG.md and decide next step.")
        return None
    except asyncio.CancelledError:
        if process.returncode is None:
            process.terminate()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(process.wait(), timeout=5)
        drain_task.cancel()
        _append_log(workspace, f"{label} stopped by user.")
        _update_status(
            workspace,
            state="paused",
            extra={"runner_returncode": process.returncode},
        )
        _write_next(workspace, f"{label} stopped. Resume or adjust scripts before restarting.")
        raise
    finally:
        _PROCESSES.pop(workspace.task_id, None)

    return returncode


async def _run_script(
    workspace: LongTaskWorkspace,
    *,
    complete_state: str = "completed",
    next_message: str = "Background runner completed. Review LOG.md outputs.",
) -> None:
    script = _script_path(workspace)
    _update_status(
        workspace,
        state="running",
        extra={
            "runner": "background",
            "runner_started_at": _now(),
            "run_script": str(script),
        },
    )
    _write_next(workspace, "Background runner is running RUN.sh.")

    returncode = await _execute_script(
        workspace,
        script=script,
        label="Background runner",
    )
    if returncode is None:
        return

    if returncode == 0:
        _append_log(workspace, "Background runner completed successfully.")
        review_script = _review_script_path(workspace)
        if review_script.exists():
            _update_status(
                workspace,
                state="reviewing",
                extra={"review_script": str(review_script)},
            )
            review_returncode = await _execute_script(
                workspace,
                script=review_script,
                label="Reviewer",
            )
            if review_returncode is None:
                return
            if review_returncode == 0:
                _append_log(workspace, "Reviewer passed.")
                _update_status(
                    workspace,
                    state=complete_state,
                    extra={
                        "runner_returncode": returncode,
                        "review_returncode": review_returncode,
                    },
                )
                _write_next(workspace, next_message)
            else:
                _append_log(workspace, f"Reviewer requested revision, exit code {review_returncode}.")
                _update_status(
                    workspace,
                    state="needs_revision",
                    extra={
                        "runner_returncode": returncode,
                        "review_returncode": review_returncode,
                    },
                )
                _write_next(workspace, "Reviewer requested revision. Inspect REVIEW.md/LOG.md and update RUN.sh or task files.")
        else:
            _update_status(
                workspace,
                state=complete_state,
                extra={"runner_returncode": returncode},
            )
            _write_next(workspace, next_message)
    else:
        _append_log(workspace, f"Background runner failed with exit code {returncode}.")
        _update_status(
            workspace,
            state="blocked",
            extra={"runner_returncode": returncode},
        )
        _write_next(workspace, "RUN.sh failed. Inspect LOG.md and fix the task before retrying.")


async def _run_loop(workspace: LongTaskWorkspace) -> None:
    max_rounds = _max_loop_rounds()
    _append_log(workspace, f"Auto loop started, max_rounds={max_rounds}.")
    _update_status(
        workspace,
        state="loop_running",
        extra={"loop_started_at": _now(), "loop_max_rounds": max_rounds},
    )
    try:
        for round_index in range(1, max_rounds + 1):
            data = _read_status_data(workspace)
            state = str(data.get("state") or "")
            if state in _loop_stop_states():
                _append_log(workspace, f"Auto loop stopped before round {round_index}: state={state}.")
                return

            _append_log(workspace, f"Auto loop round {round_index}/{max_rounds} started.")
            _update_status(
                workspace,
                state="loop_running",
                extra={
                    "loop_round": round_index,
                    "loop_max_rounds": max_rounds,
                    "loop_updated_at": _now(),
                },
            )
            await _run_script(
                workspace,
                complete_state="loop_round_completed",
                next_message=(
                    f"Auto loop round {round_index} completed. "
                    "Continue if NEXT.md still has work, or mark STATUS.md completed/blocked/needs_user."
                ),
            )
            data = _read_status_data(workspace)
            state = str(data.get("state") or "")
            if state in _loop_stop_states():
                _append_log(workspace, f"Auto loop stopped after round {round_index}: state={state}.")
                return
            if state != "loop_round_completed":
                _append_log(workspace, f"Auto loop stopped after round {round_index}: state changed to {state}.")
                return

        _append_log(workspace, f"Auto loop reached max_rounds={max_rounds}.")
        _update_status(
            workspace,
            state="needs_user",
            extra={"loop_reason": "max_rounds_reached"},
        )
        _write_next(workspace, "Auto loop reached max rounds. Review LOG.md and decide next step.")
    except asyncio.CancelledError:
        _append_log(workspace, "Auto loop stopped by user.")
        _update_status(workspace, state="paused")
        _write_next(workspace, "Auto loop stopped. Resume or restart when ready.")
        raise


async def start_background_task(task_id: str) -> BackgroundRunnerResult:
    """Start RUN.sh in a task workspace as a bounded background job."""
    workspace = resolve_task_workspace(task_id)
    if workspace is None:
        return BackgroundRunnerResult(False, task_id, "missing", "没有找到任务。")
    script = _script_path(workspace)
    if not script.exists():
        _update_status(
            workspace,
            state="blocked",
            extra={"runner_error": "missing_RUN.sh"},
        )
        _write_next(workspace, "Create RUN.sh in the task workspace, then start /auto again.")
        return BackgroundRunnerResult(
            False,
            task_id,
            "blocked",
            "任务目录里没有 RUN.sh，无法启动后台执行。",
        )
    if _is_running(task_id):
        return BackgroundRunnerResult(True, task_id, "running", "任务已经在后台运行。")
    if _is_loop_running(task_id):
        return BackgroundRunnerResult(True, task_id, "loop_running", "任务 auto loop 正在运行。")

    _append_log(workspace, "Background runner queued.")
    _update_status(
        workspace,
        state="running",
        extra={"runner": "background", "runner_queued_at": _now()},
    )
    _write_next(workspace, "Background runner is queued/running RUN.sh.")
    task = asyncio.create_task(_run_script(workspace))
    _RUNNERS[task_id] = task
    return BackgroundRunnerResult(
        True,
        task_id,
        "running",
        f"已启动后台任务：{task_id}",
    )


async def stop_background_task(task_id: str) -> BackgroundRunnerResult:
    """Stop a running background task."""
    task = _RUNNERS.get(task_id)
    if task is None or task.done():
        return BackgroundRunnerResult(False, task_id, "not_running", "任务当前没有运行。")
    workspace = resolve_task_workspace(task_id)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    if workspace is not None:
        _append_log(workspace, "Background runner stop requested.")
        _update_status(workspace, state="paused")
        _write_next(workspace, "Runner stopped. Resume or adjust RUN.sh before restarting.")
    return BackgroundRunnerResult(True, task_id, "paused", f"已停止后台任务：{task_id}")


def get_background_task_status(task_id: str) -> BackgroundRunnerResult:
    """Return current in-process runner status."""
    workspace = resolve_task_workspace(task_id)
    if workspace is None:
        return BackgroundRunnerResult(False, task_id, "missing", "没有找到任务。")
    task = _RUNNERS.get(task_id)
    if task is not None and not task.done():
        return BackgroundRunnerResult(True, task_id, "running", "任务正在后台运行。")
    data = _read_status_data(workspace)
    state = str(data.get("state") or "unknown")
    return BackgroundRunnerResult(True, task_id, state, f"任务当前状态：{state}")


async def start_auto_loop(task_id: str) -> BackgroundRunnerResult:
    """Start bounded auto loop for a task workspace."""
    workspace = resolve_task_workspace(task_id)
    if workspace is None:
        return BackgroundRunnerResult(False, task_id, "missing", "没有找到任务。")
    script = _script_path(workspace)
    if not script.exists():
        _update_status(
            workspace,
            state="blocked",
            extra={"loop_error": "missing_RUN.sh"},
        )
        _write_next(workspace, "Create RUN.sh in the task workspace, then start /loop again.")
        return BackgroundRunnerResult(
            False,
            task_id,
            "blocked",
            "任务目录里没有 RUN.sh，无法启动 auto loop。",
        )
    if _is_loop_running(task_id):
        return BackgroundRunnerResult(True, task_id, "loop_running", "auto loop 已经在运行。")
    if _is_running(task_id):
        return BackgroundRunnerResult(True, task_id, "running", "单轮后台任务正在运行，暂不能启动 loop。")

    _append_log(workspace, "Auto loop queued.")
    _update_status(
        workspace,
        state="loop_running",
        extra={"loop_queued_at": _now(), "loop_max_rounds": _max_loop_rounds()},
    )
    _write_next(workspace, "Auto loop is queued/running.")
    task = asyncio.create_task(_run_loop(workspace))
    _LOOPS[task_id] = task
    return BackgroundRunnerResult(
        True,
        task_id,
        "loop_running",
        f"已启动 auto loop：{task_id}",
    )


async def stop_auto_loop(task_id: str) -> BackgroundRunnerResult:
    """Stop a running auto loop."""
    task = _LOOPS.get(task_id)
    if task is None or task.done():
        return BackgroundRunnerResult(False, task_id, "not_running", "auto loop 当前没有运行。")
    workspace = resolve_task_workspace(task_id)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    if workspace is not None:
        _append_log(workspace, "Auto loop stop requested.")
        _update_status(workspace, state="paused")
        _write_next(workspace, "Auto loop stopped. Resume or restart when ready.")
    return BackgroundRunnerResult(True, task_id, "paused", f"已停止 auto loop：{task_id}")


def get_auto_loop_status(task_id: str) -> BackgroundRunnerResult:
    """Return current auto-loop status."""
    workspace = resolve_task_workspace(task_id)
    if workspace is None:
        return BackgroundRunnerResult(False, task_id, "missing", "没有找到任务。")
    task = _LOOPS.get(task_id)
    if task is not None and not task.done():
        return BackgroundRunnerResult(True, task_id, "loop_running", "auto loop 正在运行。")
    data = _read_status_data(workspace)
    state = str(data.get("state") or "unknown")
    return BackgroundRunnerResult(True, task_id, state, f"任务当前状态：{state}")


def render_background_runner_result(result: BackgroundRunnerResult) -> str:
    """Render a background runner result for chat."""
    return (
        f"任务 `{result.task_id}`\n\n"
        f"状态：{result.state}\n\n"
        f"{result.message}"
    )
