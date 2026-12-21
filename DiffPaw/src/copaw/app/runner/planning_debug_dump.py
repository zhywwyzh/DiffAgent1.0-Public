# -*- coding: utf-8 -*-
"""Persist planner execution context for debugging."""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from agentscope.message import Msg

from ...constant import WORKING_DIR

logger = logging.getLogger(__name__)

_PLANNING_DEBUG_DUMP_ENABLED_ENV = "COPAW_PLANNING_DEBUG_DUMP_ENABLED"
_PLANNING_DEBUG_DUMP_ENV = "COPAW_PLANNING_DEBUG_DUMP_FILE"
_DEFAULT_PLANNING_DEBUG_DUMP_PATH = (
    WORKING_DIR / "debug" / "planning_context.jsonl"
)


def _safe_json_serialize(obj: object) -> object:
    """Convert objects into JSON-serializable values."""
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


def _serialize_planning_messages(messages: list[Msg]) -> list[dict[str, Any]]:
    serialized: list[dict[str, Any]] = []
    for msg in messages:
        serialized.append(
            {
                "id": getattr(msg, "id", None),
                "name": getattr(msg, "name", None),
                "role": getattr(msg, "role", None),
                "content": _safe_json_serialize(getattr(msg, "content", None)),
            }
        )
    return serialized


def _resolve_dump_path() -> Path:
    override = os.environ.get(_PLANNING_DEBUG_DUMP_ENV, "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return _DEFAULT_PLANNING_DEBUG_DUMP_PATH


def is_planning_debug_dump_enabled() -> bool:
    """Check whether planner debug dump is enabled."""
    return os.environ.get(
        _PLANNING_DEBUG_DUMP_ENABLED_ENV,
        "0",
    ).strip().lower() in ("1", "true", "yes", "on")


def write_planning_debug_dump(
    *,
    user_query: str,
    env_context: str,
    max_steps: int,
    system_prompt: str,
    planning_messages: list[Msg],
    formatted_prompt: Any,
    previous_plan: Any = None,
    revision_feedback: str | None = None,
    model_response: Any = None,
    response_text: str | None = None,
    parsed_plan: Any = None,
    final_plan: Any = None,
    error: BaseException | None = None,
) -> str | None:
    """Append one planner execution record into the shared debug file."""
    if not is_planning_debug_dump_enabled():
        return None
    path = _resolve_dump_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "dump_version": 1,
            "dump_id": uuid4().hex,
            "ts_utc": datetime.now(timezone.utc).isoformat(),
            "user_query": user_query,
            "env_context": env_context,
            "max_steps": max_steps,
            "system_prompt": system_prompt,
            "planning_messages": _serialize_planning_messages(
                planning_messages
            ),
            "formatted_prompt": _safe_json_serialize(formatted_prompt),
            "previous_plan": _safe_json_serialize(previous_plan),
            "revision_feedback": revision_feedback,
            "model_response": _safe_json_serialize(model_response),
            "response_text": response_text,
            "parsed_plan": _safe_json_serialize(parsed_plan),
            "final_plan": _safe_json_serialize(final_plan),
            "error": (
                {
                    "type": type(error).__name__,
                    "message": str(error),
                }
                if error is not None
                else None
            ),
        }
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(payload, ensure_ascii=False))
            file.write("\n")
        return str(path)
    except Exception as dump_err:  # pragma: no cover - debug path
        logger.warning("Failed to write planning debug dump: %s", dump_err)
        return None
