# -*- coding: utf-8 -*-
"""Diff-VLN native tool-use schema, validation, and wire-payload helpers.

Mirrors the strict tool catalog defined in:
``VLA_Diff/ros_ws/ros_utils/src/diff_vln/src/inference/text_command_planner.cpp``
and ``operator_commands.cpp`` so CoPaw's planning Agent can decompose multi-step
tasks directly into validated single-step Diff-VLN tool calls sent over
``quadrotor_msgs/VlnRequest``.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any

DIFF_VLN_TOOL_SCHEMA = "diff_vln.tool_call/v1"

VLN_CONTROL_NAMES = frozenset({"takeoff", "landing", "emergency-stop"})

VLN_FLIGHT_TOOL_NAMES = frozenset({
    "basic_flight.translate",
    "basic_flight.translate_clock",
    "basic_flight.rotate",
    "basic_flight.rotate_clock",
    "basic_flight.return",
    "basic_flight.return_to_object",
    "navigation.vln",
})

VLN_ANSWER_TOOL_NAME = "respond.answer"
VLN_ALL_TOOL_NAMES = VLN_FLIGHT_TOOL_NAMES | {VLN_ANSWER_TOOL_NAME}

_TRANSLATE_DIRECTIONS = frozenset({
    "forward",
    "backward",
    "left",
    "right",
    "up",
    "down",
    "forward_left",
    "forward_right",
    "backward_left",
    "backward_right",
})
_ROTATE_DIRECTIONS = frozenset({"left", "right"})
_RETURN_TARGETS = frozenset({"origin", "previous"})
_VLN_BEARINGS = frozenset({"none", "left", "right", "above", "front"})

_CONTROL_ALIASES = {
    "takeoff": "takeoff",
    "take off": "takeoff",
    "vln_control.takeoff": "takeoff",
    "起飞": "takeoff",
    "land": "landing",
    "landing": "landing",
    "vln_control.landing": "landing",
    "降落": "landing",
    "着陆": "landing",
    "stop": "emergency-stop",
    "/stop": "emergency-stop",
    "emergency stop": "emergency-stop",
    "emergency-stop": "emergency-stop",
    "emergency_stop": "emergency-stop",
    "vln_control.emergency_stop": "emergency-stop",
    "急停": "emergency-stop",
    "紧急停止": "emergency-stop",
}

_DIRECTION_TEXT_MAP = {
    "向前": "forward",
    "往前": "forward",
    "前进": "forward",
    "forward": "forward",
    "向后": "backward",
    "往后": "backward",
    "后退": "backward",
    "back": "backward",
    "backward": "backward",
    "向左": "left",
    "往左": "left",
    "left": "left",
    "向右": "right",
    "往右": "right",
    "right": "right",
    "向上": "up",
    "往上": "up",
    "上升": "up",
    "up": "up",
    "向下": "down",
    "往下": "down",
    "下降": "down",
    "down": "down",
}


def is_vln_control_name(name: str | None) -> bool:
    """Return whether ``name`` identifies a deterministic Diff-VLN operator control."""
    raw = str(name or "").strip().lower()
    return raw in _CONTROL_ALIASES


def normalize_vln_control_name(name: str | None) -> str | None:
    """Normalize a control alias to ``takeoff`` / ``landing`` / ``emergency-stop``."""
    raw = str(name or "").strip().lower()
    return _CONTROL_ALIASES.get(raw)


def is_vln_tool_name(name: str | None) -> bool:
    """Return whether ``name`` is one of the 8 native Diff-VLN function tools."""
    return str(name or "").strip() in VLN_ALL_TOOL_NAMES


def is_vln_dispatchable_tool(name: str | None) -> bool:
    """Return whether a step carrying ``tool_name`` should be sent to Diff-VLN over ROS."""
    raw = str(name or "").strip()
    return raw in VLN_FLIGHT_TOOL_NAMES or is_vln_control_name(raw)


def _check_keys(
    args: dict[str, Any],
    required: set[str],
    optional: set[str] | None = None,
) -> None:
    allowed = required | (optional or set())
    missing = required - set(args.keys())
    if missing:
        raise ValueError(f"missing required tool argument(s): {sorted(missing)}")
    extra = set(args.keys()) - allowed
    if extra:
        raise ValueError(f"unexpected tool argument(s): {sorted(extra)}")


def _check_text(args: dict[str, Any], key: str, max_len: int = 512) -> str:
    value = args.get(key)
    if not isinstance(value, str):
        raise ValueError(f"tool argument '{key}' must be a string")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > max_len or "\x00" in cleaned:
        raise ValueError(f"tool argument '{key}' is empty or oversized")
    return cleaned


def _check_enum(args: dict[str, Any], key: str, allowed: frozenset[str]) -> str:
    value = _check_text(args, key)
    if value not in allowed:
        raise ValueError(
            f"invalid value '{value}' for '{key}'; expected one of {sorted(allowed)}"
        )
    return value


def _check_number(args: dict[str, Any], key: str) -> float:
    value = args.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"tool argument '{key}' must be a finite number")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"tool argument '{key}' must be finite")
    return num


def _check_positive_distance(
    args: dict[str, Any],
    key: str = "distance_m",
    *,
    allow_null: bool = False,
) -> float | None:
    if allow_null and (key not in args or args[key] is None):
        return None
    dist = _check_number(args, key)
    if dist <= 0.0:
        raise ValueError(f"tool argument '{key}' must be positive")
    return dist


def _check_clock_hour(args: dict[str, Any]) -> int:
    value = args.get("clock_hour")
    if isinstance(value, bool) or not isinstance(value, int) or not (1 <= value <= 12):
        raise ValueError("tool argument 'clock_hour' must be an integer in [1, 12]")
    return value


def validate_vln_tool_call(
    tool_name: str,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and return normalized arguments for a Diff-VLN native tool."""
    if not isinstance(arguments, dict):
        raise ValueError("tool arguments must be a JSON object")

    args = dict(arguments)
    if tool_name == "basic_flight.translate":
        _check_keys(args, {"direction", "distance_m"})
        return {
            "direction": _check_enum(args, "direction", _TRANSLATE_DIRECTIONS),
            "distance_m": _check_positive_distance(args, "distance_m"),
        }
    if tool_name == "basic_flight.translate_clock":
        _check_keys(args, {"clock_hour", "distance_m"})
        return {
            "clock_hour": _check_clock_hour(args),
            "distance_m": _check_positive_distance(args, "distance_m"),
        }
    if tool_name == "basic_flight.rotate_clock":
        _check_keys(args, {"clock_hour"})
        return {"clock_hour": _check_clock_hour(args)}
    if tool_name == "basic_flight.rotate":
        _check_keys(args, {"direction", "angle_deg"})
        angle = _check_number(args, "angle_deg")
        if angle <= 0.0 or angle > 180.0:
            raise ValueError("tool argument 'angle_deg' must be in (0, 180]")
        return {
            "direction": _check_enum(args, "direction", _ROTATE_DIRECTIONS),
            "angle_deg": angle,
        }
    if tool_name == "basic_flight.return":
        _check_keys(args, {"target"})
        return {"target": _check_enum(args, "target", _RETURN_TARGETS)}
    if tool_name == "basic_flight.return_to_object":
        _check_keys(args, {"object"})
        return {"object": _check_text(args, "object")}
    if tool_name == "navigation.vln":
        _check_keys(args, {"object", "bearing"}, {"distance_m"})
        obj = _check_text(args, "object")
        bearing = _check_enum(args, "bearing", _VLN_BEARINGS)
        dist = _check_positive_distance(args, "distance_m", allow_null=True)
        if bearing == "none" and dist is not None:
            raise ValueError("distance_m requires a relative bearing (left/right/above/front)")
        normalized: dict[str, Any] = {"object": obj, "bearing": bearing}
        if dist is not None:
            normalized["distance_m"] = dist
        return normalized
    if tool_name == VLN_ANSWER_TOOL_NAME:
        _check_keys(args, {"text"})
        return {"text": _check_text(args, "text", max_len=4096)}
    raise ValueError(f"unknown Diff-VLN tool: {tool_name}")


def infer_vln_tool_call_from_text(
    text: str | None,
) -> tuple[str | None, str | None, dict[str, Any]]:
    """Best-effort deterministic mapping from legacy prompt text to Diff-VLN tool/control.

    Returns ``(control_name, tool_name, arguments)``.
    Only matches unambiguous deterministic instructions; returns ``(None, None, {})``
    for general natural language so Diff-VLN can still parse it with its own planner.
    """
    raw = str(text or "").strip()
    if not raw:
        return None, None, {}

    stripped = re.sub(r"[.!。！?？]+$", "", raw).strip()
    lowered = stripped.lower()

    control = normalize_vln_control_name(lowered)
    if control is not None:
        return control, None, {}

    if lowered in {"return to origin", "return home", "rth", "返回起点", "返回起飞点", "返航"}:
        return None, "basic_flight.return", {"target": "origin"}
    if lowered in {"return to previous location", "return to previous", "返回上一位置", "返回上一个位置"}:
        return None, "basic_flight.return", {"target": "previous"}

    # Simple translation: e.g. "向前移动1米", "Move forward 1.5m"
    zh_trans = re.fullmatch(
        r"(向前|往前|前进|向后|往后|后退|向左|往左|向右|往右|向上|往上|上升|向下|往下|下降)(?:移动|飞|飞行)?\s*(\d+(?:\.\d+)?)\s*(?:米|m)",
        stripped,
    )
    if zh_trans:
        direction = _DIRECTION_TEXT_MAP[zh_trans.group(1)]
        dist = float(zh_trans.group(2))
        if dist > 0:
            return None, "basic_flight.translate", {"direction": direction, "distance_m": dist}

    en_trans = re.fullmatch(
        r"(?:move|fly|go)\s+(forward|back|backward|left|right|up|down)\s+(\d+(?:\.\d+)?)\s*(?:m|meters?)",
        lowered,
    )
    if en_trans:
        direction = _DIRECTION_TEXT_MAP[en_trans.group(1)]
        dist = float(en_trans.group(2))
        if dist > 0:
            return None, "basic_flight.translate", {"direction": direction, "distance_m": dist}

    # Simple rotation: e.g. "向左旋转90度", "Turn left 90 degrees"
    zh_rot = re.fullmatch(
        r"(向左|往左|向右|往右)(?:原地)?(?:旋转|转|转向)\s*(\d+(?:\.\d+)?)\s*(?:度|°)",
        stripped,
    )
    if zh_rot:
        direction = _DIRECTION_TEXT_MAP[zh_rot.group(1)]
        angle = float(zh_rot.group(2))
        if 0 < angle <= 180:
            return None, "basic_flight.rotate", {"direction": direction, "angle_deg": angle}

    en_rot = re.fullmatch(
        r"(?:turn|rotate)\s+(left|right)\s+(\d+(?:\.\d+)?)\s*(?:deg|degrees?|°)",
        lowered,
    )
    if en_rot:
        angle = float(en_rot.group(2))
        if 0 < angle <= 180:
            return None, "basic_flight.rotate", {"direction": en_rot.group(1), "angle_deg": angle}

    return None, None, {}


def build_vln_tool_payload(
    *,
    request_id: str,
    tool_name: str | None = None,
    tool_input: dict[str, Any] | None = None,
    fallback_prompt: str = "",
) -> str:
    """Build the ``VlnRequest.prompt`` wire string using ``diff_vln.tool_call/v1``.

    If ``tool_name`` is a valid Diff-VLN control or native tool, returns compact
    JSON matching ``diff_vln::parse_direct_tool_call()``. Otherwise attempts a
    deterministic parse of ``fallback_prompt``; if still free-form text, returns
    ``fallback_prompt`` unchanged so Diff-VLN falls back to its own tool planner.
    """
    raw_tool = str(tool_name or "").strip()
    if raw_tool:
        control = normalize_vln_control_name(raw_tool)
        if control is not None:
            return json.dumps(
                {
                    "schema": DIFF_VLN_TOOL_SCHEMA,
                    "id": request_id,
                    "control": control,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        if is_vln_tool_name(raw_tool):
            normalized_args = validate_vln_tool_call(raw_tool, tool_input or {})
            return json.dumps(
                {
                    "schema": DIFF_VLN_TOOL_SCHEMA,
                    "id": request_id,
                    "tool": raw_tool,
                    "arguments": normalized_args,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )

    inferred_control, inferred_tool, inferred_args = infer_vln_tool_call_from_text(
        fallback_prompt
    )
    if inferred_control is not None:
        return json.dumps(
            {
                "schema": DIFF_VLN_TOOL_SCHEMA,
                "id": request_id,
                "control": inferred_control,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    if inferred_tool is not None:
        return json.dumps(
            {
                "schema": DIFF_VLN_TOOL_SCHEMA,
                "id": request_id,
                "tool": inferred_tool,
                "arguments": inferred_args,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )

    return str(fallback_prompt or "").strip()


def classify_vln_outcome(outcome: str | None) -> str | None:
    """Map Diff-VLN ``/monitor/task_outcome`` text into ``running`` / ``done`` / ``fail``.

    Returns ``None`` for ``idle`` or empty strings.
    """
    text = str(outcome or "").strip()
    if not text or text.lower() == "idle":
        return None
    if text.lower() == "running":
        return "running"

    failure_prefixes = (
        "[拒绝]",
        "[理解失败]",
        "[失败]",
        "[错误]",
        "[超时]",
        "[已取消]",
        "[已停止]",
    )
    if any(text.startswith(prefix) for prefix in failure_prefixes):
        return "fail"
    return "done"


def build_vln_tool_capability_guide() -> str:
    """Return a concise guide describing Diff-VLN native tool-use actions."""
    return "\n".join([
        "下发协议：Diff-VLN 原生 tool-use（`diff_vln.tool_call/v1`，经 ROS `quadrotor_msgs/VlnRequest` 发往 `/vln/input/request`）。",
        "CoPaw Agent 负责把复杂任务拆分成有序的单步原子动作；每一步飞行/导航动作直接使用以下 tool_name + tool_input：",
        "- `basic_flight.translate`: `{\"direction\": \"forward|backward|left|right|up|down|forward_left|forward_right|backward_left|backward_right\", \"distance_m\": >0}`（无人机自身定距平移）",
        "- `basic_flight.translate_clock`: `{\"clock_hour\": 1..12, \"distance_m\": >0}`（按钟点方向平移，保持机头）",
        "- `basic_flight.rotate`: `{\"direction\": \"left|right\", \"angle_deg\": (0,180]}`（原地按角度旋转）",
        "- `basic_flight.rotate_clock`: `{\"clock_hour\": 1..12}`（转向钟点方向）",
        "- `basic_flight.return`: `{\"target\": \"origin|previous\"}`（返回起点或上一位置）",
        "- `basic_flight.return_to_object`: `{\"object\": \"目标名\"}`（返回已记录物体，不重新搜索）",
        "- `navigation.vln`: `{\"object\": \"目标名\", \"bearing\": \"none|left|right|above|front\", \"distance_m\": >0(可选)}`（面向目标物体的搜索/导航/侧方/上方/前方；`bearing=none` 时禁止传 `distance_m`）",
        "- 控制指令（仅在用户明确要求起降/急停时使用）：`takeoff`、`landing`、`emergency-stop`（`tool_input={}`）",
        "- 本地步骤仍由 CoPaw 执行：`vision_analyze`、`start_video_observation`、`finish_video_observation`、`get_weather` 及 `Hover for N seconds`。",
    ])
