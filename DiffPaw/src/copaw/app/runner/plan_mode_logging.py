# -*- coding: utf-8 -*-
"""Persist plan-mode prompt logs under the repo data dir."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_DEFAULT_PLAN_MODE_LOG_DIR = (
    Path(__file__).resolve().parents[4] / "data" / "logs"
)
_drone_prompts_LOG_FILE = "drone_prompts.jsonl"
_PLANNER_MODEL_RESPONSES_LOG_FILE = "planner_model_responses.jsonl"
_AGENT_PROMPT_LOG_FILE = "agent_prompt.jsonl"
_AGENT_MODE_ROUTES_LOG_FILE = "agent_mode_routes.jsonl"


def _beijing_now_iso() -> str:
    return datetime.now(timezone(timedelta(hours=8))).isoformat()


def _safe_json_serialize(obj: object) -> object:
    """Convert nested objects into JSON-serializable values."""
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, (list, tuple)):
        return [_safe_json_serialize(item) for item in obj]
    if isinstance(obj, dict):
        return {
            str(key): _safe_json_serialize(value)
            for key, value in obj.items()
        }
    if hasattr(obj, "model_dump"):
        try:
            return _safe_json_serialize(obj.model_dump(mode="json"))
        except Exception:  # pragma: no cover - defensive
            pass
    return str(obj)


def _resolve_plan_mode_log_dir() -> Path:
    return _DEFAULT_PLAN_MODE_LOG_DIR


def _append_jsonl(filename: str, payload: dict[str, Any]) -> str | None:
    path = _resolve_plan_mode_log_dir() / filename
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(payload, ensure_ascii=False))
            file.write("\n")
        return str(path)
    except Exception as exc:  # pragma: no cover - filesystem guard
        logger.warning("Failed to write plan-mode log %s: %s", path, exc)
        return None


def write_planning_prompt_log(
    *,
    user_query: str,
    env_context: str,
    max_steps: int,
    planning_messages: Any,
    formatted_prompt: Any,
    previous_plan: Any = None,
    revision_feedback: str | None = None,
) -> str | None:
    payload = {
        "log_version": 1,
        "event": "planning_prompt",
        "ts_beijing": _beijing_now_iso(),
        "user_query": user_query,
        "env_context": env_context,
        "max_steps": max_steps,
        "planning_messages": _safe_json_serialize(planning_messages),
        "formatted_prompt": _safe_json_serialize(formatted_prompt),
        "previous_plan": _safe_json_serialize(previous_plan),
        "revision_feedback": revision_feedback,
    }
    return _append_jsonl(_drone_prompts_LOG_FILE, payload)


def write_planner_model_response_log(
    *,
    stage: str,
    source: str,
    user_query: str,
    effective_user_query: str,
    response_text: str | None,
    parsed_decision: Any = None,
    raw_plan: Any = None,
    extra: dict[str, Any] | None = None,
) -> str | None:
    payload = {
        "log_version": 1,
        "event": "planner_model_response",
        "ts_beijing": _beijing_now_iso(),
        "stage": stage,
        "source": source,
        "user_query": user_query,
        "effective_user_query": effective_user_query,
        "response_text": response_text,
        "parsed_decision": _safe_json_serialize(parsed_decision),
        "raw_plan": _safe_json_serialize(raw_plan),
        "extra": _safe_json_serialize(extra or {}),
    }
    return _append_jsonl(_PLANNER_MODEL_RESPONSES_LOG_FILE, payload)


def write_agent_prompt_log(
    *,
    mode: str,
    session_id: str,
    user_query: str,
    system_prompt: str,
    msgs: Any,
) -> str | None:
    payload = {
        "log_version": 1,
        "event": "agent_prompt",
        "ts_beijing": _beijing_now_iso(),
        "mode": mode,
        "session_id": session_id,
        "user_query": user_query,
        "system_prompt": system_prompt,
        "msgs": _safe_json_serialize(msgs),
    }
    return _append_jsonl(_AGENT_PROMPT_LOG_FILE, payload)


def write_agent_mode_route_log(
    *,
    ui_mode: str,
    agent_mode: str,
    route: str,
    session_id: str,
    user_query: str,
    channel: str,
    plan_confirm_enabled: bool,
    coding_mode_enabled: bool,
    extra: dict[str, Any] | None = None,
) -> str | None:
    payload = {
        "log_version": 1,
        "event": "agent_mode_route",
        "ts_beijing": _beijing_now_iso(),
        "ui_mode": ui_mode,
        "agent_mode": agent_mode,
        "route": route,
        "session_id": session_id,
        "user_query": user_query,
        "channel": channel,
        "plan_confirm_enabled": plan_confirm_enabled,
        "coding_mode_enabled": coding_mode_enabled,
        "extra": _safe_json_serialize(extra or {}),
    }
    return _append_jsonl(_AGENT_MODE_ROUTES_LOG_FILE, payload)
