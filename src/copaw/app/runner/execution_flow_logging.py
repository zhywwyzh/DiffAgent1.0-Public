# -*- coding: utf-8 -*-
"""Unified execution flow logging for complete request lifecycle."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_DEFAULT_EXECUTION_FLOW_LOG_DIR = (
    Path(__file__).resolve().parents[4] / "data" / "logs"
)
_EXECUTION_FLOW_LOG_FILE = "execution_flow.jsonl"


def _get_beijing_time() -> str:
    """Get current time in Beijing timezone (UTC+8)."""
    utc_now = datetime.now(timezone.utc)
    beijing_tz = timezone(timedelta(hours=8))
    beijing_time = utc_now.astimezone(beijing_tz)
    return beijing_time.isoformat()


def _resolve_execution_flow_log_dir() -> Path:
    return _DEFAULT_EXECUTION_FLOW_LOG_DIR


def _append_jsonl(filename: str, payload: dict[str, Any]) -> str | None:
    """Append a JSON line to the log file."""
    path = _resolve_execution_flow_log_dir() / filename
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(payload, ensure_ascii=False))
            file.write("\n")
        return str(path)
    except Exception as exc:
        logger.warning("Failed to write execution flow log %s: %s", path, exc)
        return None


def log_request_start(
    *,
    session_id: str,
    user_id: str,
    channel: str,
    user_query: str,
) -> str | None:
    """Log the start of a user request.

    Returns:
        request_id for tracking this request through the flow
    """
    import uuid
    request_id = str(uuid.uuid4())[:8]

    payload = {
        "log_version": 1,
        "event": "request_start",
        "request_id": request_id,
        "ts_beijing": _get_beijing_time(),
        "session_id": session_id,
        "user_id": user_id,
        "channel": channel,
        "user_query": user_query,
    }
    _append_jsonl(_EXECUTION_FLOW_LOG_FILE, payload)
    return request_id


def log_planning_start(
    *,
    request_id: str,
    user_query: str,
) -> None:
    """Log the start of planning phase."""
    payload = {
        "log_version": 1,
        "event": "planning_start",
        "request_id": request_id,
        "ts_beijing": _get_beijing_time(),
        "user_query": user_query,
    }
    _append_jsonl(_EXECUTION_FLOW_LOG_FILE, payload)


def log_planning_end(
    *,
    request_id: str,
    plan_title: str,
    plan_goal: str,
    steps_count: int,
    language: str = "zh",
) -> None:
    """Log the end of planning phase."""
    payload = {
        "log_version": 1,
        "event": "planning_end",
        "request_id": request_id,
        "ts_beijing": _get_beijing_time(),
        "plan_title": plan_title,
        "plan_goal": plan_goal,
        "steps_count": steps_count,
        "language": language,
    }
    _append_jsonl(_EXECUTION_FLOW_LOG_FILE, payload)


def log_plan_approval(
    *,
    request_id: str,
    approval_request_id: str,
    approved: bool,
    reason: str | None = None,
) -> None:
    """Log plan approval/rejection."""
    payload = {
        "log_version": 1,
        "event": "plan_approval",
        "request_id": request_id,
        "ts_beijing": _get_beijing_time(),
        "approval_request_id": approval_request_id,
        "approved": approved,
        "reason": reason,
    }
    _append_jsonl(_EXECUTION_FLOW_LOG_FILE, payload)


def log_task_dispatch(
    *,
    request_id: str,
    approval_request_id: str,
    step_index: int,
    task_id: int,
    prompt: str,
    title: str,
) -> None:
    """Log when a task step is dispatched to VLA."""
    payload = {
        "log_version": 1,
        "event": "task_dispatch",
        "request_id": request_id,
        "ts_beijing": _get_beijing_time(),
        "approval_request_id": approval_request_id,
        "step_index": step_index,
        "task_id": task_id,
        "prompt": prompt,
        "title": title,
    }
    _append_jsonl(_EXECUTION_FLOW_LOG_FILE, payload)


def log_reasoning_start(
    *,
    request_id: str,
    user_query: str,
) -> None:
    """Log the start of reasoning and tool usage phase."""
    payload = {
        "log_version": 1,
        "event": "reasoning_start",
        "request_id": request_id,
        "ts_beijing": _get_beijing_time(),
        "user_query": user_query,
    }
    _append_jsonl(_EXECUTION_FLOW_LOG_FILE, payload)


def log_reasoning_end(
    *,
    request_id: str,
) -> None:
    """Log the end of reasoning and tool usage phase."""
    payload = {
        "log_version": 1,
        "event": "reasoning_end",
        "request_id": request_id,
        "ts_beijing": _get_beijing_time(),
    }
    _append_jsonl(_EXECUTION_FLOW_LOG_FILE, payload)


def log_request_end(
    *,
    request_id: str,
    status: str,  # "success", "failed", "cancelled"
    error_message: str | None = None,
) -> None:
    """Log the end of a request."""
    payload = {
        "log_version": 1,
        "event": "request_end",
        "request_id": request_id,
        "ts_beijing": _get_beijing_time(),
        "status": status,
        "error_message": error_message,
    }
    _append_jsonl(_EXECUTION_FLOW_LOG_FILE, payload)
