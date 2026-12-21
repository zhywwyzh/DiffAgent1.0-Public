# -*- coding: utf-8 -*-
"""Structured models for CoPaw flight-task orchestration."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

FlightStepStatus = Literal["pending", "running", "done", "fail"]
FlightSessionStatus = Literal[
    "draft",
    "executing",
    "finished",
    "failed",
    "cancelled",
]
FlightEventStatus = Literal["running", "done", "fail"]

DEFAULT_FLIGHT_TASK_ID = 0
TRACKING_FLIGHT_TASK_ID = 1
EXPLORATION_FLIGHT_TASK_ID = 2
OUTDOOR_NAVIGATION_FLIGHT_TASK_ID = 3
VQA_FLIGHT_TASK_ID = 4
TOOL_FLIGHT_TASK_ID = 5
MAP_SEARCH_FLIGHT_TASK_ID = 6
INDOOR_NAVIGATION_FLIGHT_TASK_ID = 7
DEFAULT_HOVER_DURATION_SECONDS = 15.0
START_VIDEO_OBSERVATION_TOOL_NAME = "start_video_observation"
FINISH_VIDEO_OBSERVATION_TOOL_NAME = "finish_video_observation"

FLIGHT_TASK_NAME_BY_ID = {
    DEFAULT_FLIGHT_TASK_ID: "VLA",
    TRACKING_FLIGHT_TASK_ID: "TRACKING",
    EXPLORATION_FLIGHT_TASK_ID: "EXPLORATION",
    OUTDOOR_NAVIGATION_FLIGHT_TASK_ID: "OUTDOOR_NAVIGATION",
    VQA_FLIGHT_TASK_ID: "VQA",
    TOOL_FLIGHT_TASK_ID: "TOOL",
    MAP_SEARCH_FLIGHT_TASK_ID: "MAP_SEARCH",
    INDOOR_NAVIGATION_FLIGHT_TASK_ID: "INDOOR_NAVIGATION",
}
FLIGHT_TASK_DISPLAY_NAME_BY_ID = {
    DEFAULT_FLIGHT_TASK_ID: "飞行动作",
    TRACKING_FLIGHT_TASK_ID: "跟踪动作",
    EXPLORATION_FLIGHT_TASK_ID: "探索动作",
    OUTDOOR_NAVIGATION_FLIGHT_TASK_ID: "户外导航",
    VQA_FLIGHT_TASK_ID: "视觉问答",
    TOOL_FLIGHT_TASK_ID: "工具调用",
    MAP_SEARCH_FLIGHT_TASK_ID: "地图搜索",
    INDOOR_NAVIGATION_FLIGHT_TASK_ID: "室内导航",
}
FLIGHT_TASK_DISPLAY_NAME_BY_ID_EN = {
    DEFAULT_FLIGHT_TASK_ID: "Flight Action",
    TRACKING_FLIGHT_TASK_ID: "Tracking Action",
    EXPLORATION_FLIGHT_TASK_ID: "Exploration Action",
    OUTDOOR_NAVIGATION_FLIGHT_TASK_ID: "Outdoor Navigation",
    VQA_FLIGHT_TASK_ID: "VQA",
    TOOL_FLIGHT_TASK_ID: "Tool Call",
    MAP_SEARCH_FLIGHT_TASK_ID: "Map Search",
    INDOOR_NAVIGATION_FLIGHT_TASK_ID: "Indoor Navigation",
}

ROS_TASK_ID_CODE_BY_NAME = {
    "VLA": DEFAULT_FLIGHT_TASK_ID,
    "TRACKING": TRACKING_FLIGHT_TASK_ID,
    "EXPLORATION": EXPLORATION_FLIGHT_TASK_ID,
    "OUTDOOR_NAVIGATION": OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
}

_TASK_ID_ALIASES = {
    "": DEFAULT_FLIGHT_TASK_ID,
    "0": DEFAULT_FLIGHT_TASK_ID,
    "1": TRACKING_FLIGHT_TASK_ID,
    "2": EXPLORATION_FLIGHT_TASK_ID,
    "3": OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
    "4": VQA_FLIGHT_TASK_ID,
    "5": TOOL_FLIGHT_TASK_ID,
    "6": MAP_SEARCH_FLIGHT_TASK_ID,
    "7": INDOOR_NAVIGATION_FLIGHT_TASK_ID,
    "VLA": DEFAULT_FLIGHT_TASK_ID,
    "TRACK": TRACKING_FLIGHT_TASK_ID,
    "TRACKING": TRACKING_FLIGHT_TASK_ID,
    "FOLLOW": TRACKING_FLIGHT_TASK_ID,
    "EXPLORE": EXPLORATION_FLIGHT_TASK_ID,
    "EXPLORATION": EXPLORATION_FLIGHT_TASK_ID,
    "SEARCH": EXPLORATION_FLIGHT_TASK_ID,
    "NAV": OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
    "NAVIGATION": OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
    "GPS_NAVIGATION": OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
    "OUTDOOR_NAVIGATION": OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
    "WAYPOINT": OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
    "VQA": VQA_FLIGHT_TASK_ID,
    "VISION": VQA_FLIGHT_TASK_ID,
    "VISUAL_QA": VQA_FLIGHT_TASK_ID,
    "VISUAL_ANALYSIS": VQA_FLIGHT_TASK_ID,
    "TOOL": TOOL_FLIGHT_TASK_ID,
    "UTILITY": TOOL_FLIGHT_TASK_ID,
    "MAP_SEARCH": MAP_SEARCH_FLIGHT_TASK_ID,
    "INDOOR_NAVIGATION": INDOOR_NAVIGATION_FLIGHT_TASK_ID,
    "SMART_NAVIGATION": INDOOR_NAVIGATION_FLIGHT_TASK_ID,
}

ROS_TASK_ID_CAPABILITIES = {
    DEFAULT_FLIGHT_TASK_ID: (
        "导航到目标",
        "原地旋转",
        "环顾四周（look around，原地旋转360°）",
        "平移移动",
        "通过门窗等开口进入房间/空间",
        "返回上一位置/起点/指定目标",
        "急停",
        "起飞/降落",
    ),
    TRACKING_FLIGHT_TASK_ID: (
        "开始跟踪指定目标",
        "支持 `Track/Follow $object` 指令",
        "持续跟随当前目标",
        "适用于跟踪/跟随移动目标",
    ),
    EXPLORATION_FLIGHT_TASK_ID: (
        "探索目标",
        "搜索场景中的目标/区域",
        "计数任务（统计指定区域内的目标数量）",
        "支持 `Find $object` / `Count $object` 指令",
        "当前用于带[探索]字面触发或明确计数意图的探索子任务",
    ),
    OUTDOOR_NAVIGATION_FLIGHT_TASK_ID: (
        "GPS 导航 / 路径点下发",
        "prompt 为 waypoint JSON 数组字符串",
        "每个途径点包含 `position`、`bearing`、`distance`",
        "`position` 为 GCJ-02（火星坐标系）经纬度",
        "`bearing` 定义：0=正北，90=正西，180=正南，270=正东（逆时针）",
    ),
}


def parse_copaw_frame_id(frame_id: str | None) -> tuple[str, str] | None:
    """Extract ``(flight_session_id, step_id)`` from a CoPaw ROS frame_id."""
    raw = (frame_id or "").strip()
    if not raw or raw.casefold() == "null":
        return None

    parts = [part for part in raw.split("/") if part]
    if len(parts) != 3 or parts[0] != "copaw":
        return None

    flight_session_id, step_id = parts[1], parts[2]
    if not flight_session_id or not step_id:
        return None
    return flight_session_id, step_id


def try_parse_flight_task_id(task_id: int | str | None) -> int | None:
    """Try to parse a task id alias into a canonical numeric id."""
    if isinstance(task_id, bool):
        return None
    if isinstance(task_id, int):
        return task_id if task_id in FLIGHT_TASK_NAME_BY_ID else None

    raw = str(task_id or "").strip()
    if not raw:
        return None

    if raw.isdigit():
        numeric = int(raw)
        return numeric if numeric in FLIGHT_TASK_NAME_BY_ID else None

    return _TASK_ID_ALIASES.get(raw.upper())


def normalize_flight_task_id(task_id: int | str | None) -> int:
    """Normalize user/model-provided task IDs into CoPaw's canonical numeric ids."""
    parsed = try_parse_flight_task_id(task_id)
    return parsed if parsed is not None else DEFAULT_FLIGHT_TASK_ID


def is_tracking_command_text(text: str | None) -> bool:
    """Return whether the given command/title represents a tracking action."""
    normalized = re.sub(r"\s+", " ", (text or "").strip())
    if not normalized:
        return False

    lowered = normalized.lower()
    return (
        bool(re.fullmatch(r"(?:track|follow)(?: the)? .+", lowered))
        or lowered in {"track", "follow"}
        or normalized.startswith("跟踪")
        or normalized.startswith("跟随")
        or normalized.startswith("追踪")
    )


def is_navigation_command_text(text: str | None) -> bool:
    """Return whether the given command looks like a navigation waypoint payload."""
    normalized = (text or "").strip()
    if not normalized:
        return False
    lowered = normalized.lower()
    if (
        "gps导航" in normalized
        or "路径点" in normalized
        or "waypoint" in lowered
        or "gps navigation" in lowered
    ):
        return True

    try:
        parsed = json.loads(normalized)
    except Exception:
        parsed = None

    if isinstance(parsed, str) and parsed.strip() != normalized:
        return is_navigation_command_text(parsed)

    waypoint_payload = parsed
    if isinstance(parsed, dict):
        if all(key in parsed for key in ("position", "bearing", "distance")):
            return True
        waypoint_payload = parsed.get("waypoints")

    if isinstance(waypoint_payload, list) and waypoint_payload:
        sample = waypoint_payload[0]
        if isinstance(sample, dict):
            return all(key in sample for key in ("position", "bearing", "distance"))

    return False

def is_exploration_command_text(text: str | None) -> bool:
    """Return whether the given command/title explicitly requests exploration."""
    normalized = re.sub(r"\s+", " ", (text or "").strip())
    if not normalized:
        return False
    lowered = normalized.lower()
    return (
        lowered.startswith("explore the ")
        or lowered.startswith("exploration the ")
        or normalized.startswith("探索")
    )


def is_exploration_prompt_candidate_text(text: str | None) -> bool:
    """Return whether the command uses an exploration-family prompt template."""
    normalized = re.sub(r"\s+", " ", (text or "").strip())
    if not normalized:
        return False
    lowered = normalized.lower()
    return (
        bool(re.fullmatch(r"(?:find|search)(?: the)? .+", lowered))
        or is_exploration_command_text(normalized)
    )


def parse_hover_duration_seconds(text: str | None) -> float | None:
    """Parse a local hover/hold command and return its duration in seconds."""
    normalized = re.sub(r"\s+", " ", (text or "").strip())
    if not normalized:
        return None

    english_match = re.fullmatch(
        r"(?:hover|hold position|hold in place)(?: for)?(?: (\d+(?:\.\d+)?))?\s*(?:seconds?|secs?|sec|s)?",
        normalized.lower(),
    )
    if english_match:
        raw = english_match.group(1)
        return float(raw) if raw is not None else DEFAULT_HOVER_DURATION_SECONDS

    chinese_match = re.fullmatch(
        r"(?:保持)?悬停(?:\s*(\d+(?:\.\d+)?))?\s*(?:秒|seconds?|secs?|sec|s)?",
        normalized,
        re.IGNORECASE,
    )
    if chinese_match:
        raw = chinese_match.group(1)
        return float(raw) if raw is not None else DEFAULT_HOVER_DURATION_SECONDS

    return None


def is_hover_command_text(text: str | None) -> bool:
    """Return whether the given command/title represents a local hover step."""
    return parse_hover_duration_seconds(text) is not None


def build_hover_command(duration_seconds: float | None = None) -> str:
    """Build the canonical internal hover command."""
    seconds = duration_seconds or DEFAULT_HOVER_DURATION_SECONDS
    if seconds <= 0:
        seconds = DEFAULT_HOVER_DURATION_SECONDS
    formatted = str(int(seconds)) if float(seconds).is_integer() else f"{seconds:g}"
    return f"Hover for {formatted} seconds"


def resolve_flight_task_id(
    task_id: int | str | None,
    *,
    string: str | None = None,
    title: str | None = None,
    literal_explore: bool = False,
) -> int:
    """Normalize task_id and auto-upgrade tracking/exploration/navigation commands."""
    normalized = normalize_flight_task_id(task_id)
    if normalized == DEFAULT_FLIGHT_TASK_ID and (
        is_tracking_command_text(string) or is_tracking_command_text(title)
    ):
        return TRACKING_FLIGHT_TASK_ID
    if normalized == DEFAULT_FLIGHT_TASK_ID and (
        is_exploration_command_text(string) or is_exploration_command_text(title)
    ):
        return EXPLORATION_FLIGHT_TASK_ID
    if normalized == DEFAULT_FLIGHT_TASK_ID and literal_explore and (
        is_exploration_prompt_candidate_text(string)
        or is_exploration_prompt_candidate_text(title)
    ):
        return EXPLORATION_FLIGHT_TASK_ID
    if normalized == DEFAULT_FLIGHT_TASK_ID and (
        is_navigation_command_text(string) or is_navigation_command_text(title)
    ):
        return OUTDOOR_NAVIGATION_FLIGHT_TASK_ID
    return normalized


def get_ros_task_wire_id(task_id: int | str | None) -> int:
    """Return the ROS wire-level uint8 code for a publishable task ID."""
    normalized = normalize_flight_task_id(task_id)
    if normalized in {
        DEFAULT_FLIGHT_TASK_ID,
        TRACKING_FLIGHT_TASK_ID,
        EXPLORATION_FLIGHT_TASK_ID,
        OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
        MAP_SEARCH_FLIGHT_TASK_ID,
        INDOOR_NAVIGATION_FLIGHT_TASK_ID,
    }:
        return normalized
    raise ValueError(f"Unsupported ROS task_id for publish: {normalized}")


def get_flight_task_name_by_wire_id(task_id: int | None) -> str:
    """Best-effort reverse mapping from ROS wire-level uint8 to canonical task name."""
    try:
        if task_id is None:
            return FLIGHT_TASK_NAME_BY_ID[DEFAULT_FLIGHT_TASK_ID]
        normalized = normalize_flight_task_id(int(task_id))
        return FLIGHT_TASK_NAME_BY_ID.get(
            normalized,
            FLIGHT_TASK_NAME_BY_ID[DEFAULT_FLIGHT_TASK_ID],
        )
    except (TypeError, ValueError):
        return FLIGHT_TASK_NAME_BY_ID[DEFAULT_FLIGHT_TASK_ID]


def get_flight_task_display_name(task_id: int | None, language: str = "zh") -> str:
    """Get display name for task_id based on language.

    Args:
        task_id: Flight task ID (0-7)
        language: Language code ("zh" or "en")

    Returns:
        Display name in the specified language
    """
    try:
        if task_id is None:
            task_id = DEFAULT_FLIGHT_TASK_ID
        normalized = normalize_flight_task_id(int(task_id))

        if language == "en":
            return FLIGHT_TASK_DISPLAY_NAME_BY_ID_EN.get(
                normalized,
                FLIGHT_TASK_DISPLAY_NAME_BY_ID_EN[DEFAULT_FLIGHT_TASK_ID],
            )
        else:
            return FLIGHT_TASK_DISPLAY_NAME_BY_ID.get(
                normalized,
                FLIGHT_TASK_DISPLAY_NAME_BY_ID[DEFAULT_FLIGHT_TASK_ID],
            )
    except (TypeError, ValueError):
        if language == "en":
            return FLIGHT_TASK_DISPLAY_NAME_BY_ID_EN[DEFAULT_FLIGHT_TASK_ID]
        else:
            return FLIGHT_TASK_DISPLAY_NAME_BY_ID[DEFAULT_FLIGHT_TASK_ID]


def build_ros_task_capability_guide() -> str:
    """Return a short human-readable guide for ROS task_id capabilities."""
    lines = [
        "task_id 枚举约定：`0=飞行动作(VLA)`，`1=跟踪动作(Tracking)`，`2=探索动作(Exploration)`，`3=户外导航(Outdoor Navigation)`，`4=视觉问答(VQA)`，`5=工具调用(TOOL)`，`6=地图搜索(Map Search)`，`7=室内导航(Indoor Navigation)`。",
        "其中 `0/1/2/3/6/7` 会通过 `AgentPrompt` 下发到 ROS；`4/5` 由 CoPaw 本地执行。",
        "`0 (飞行动作/VLA)` 可解析的动作类别："
        f" {', '.join(ROS_TASK_ID_CAPABILITIES[DEFAULT_FLIGHT_TASK_ID])}。",
        "`1 (跟踪动作/Tracking)` 预留给目标跟踪类指令："
        f" {', '.join(ROS_TASK_ID_CAPABILITIES[TRACKING_FLIGHT_TASK_ID])}。",
        "`2 (探索动作/Exploration)` 用于探索类指令："
        f" {', '.join(ROS_TASK_ID_CAPABILITIES[EXPLORATION_FLIGHT_TASK_ID])}。",
        "`3 (户外导航/Outdoor Navigation)` 用于GPS导航："
        f" {', '.join(ROS_TASK_ID_CAPABILITIES[OUTDOOR_NAVIGATION_FLIGHT_TASK_ID])}。",
        "`4 (视觉问答/VQA)` 用于 `vision_analyze`、视频总结、结束录制并输出观察结果等视觉结果型步骤。",
        "`5 (工具调用/TOOL)` 用于开始录制、天气查询等非导航通用工具步骤。",
        "`6 (地图搜索/Map Search)` 对应端侧场景图检索（SceneNav）；规划输出的 `amap_navigation` 类工具步会在归一化时转为 `task_id=6` 且无 `tool_name`，由后端执行而非 CoPaw 本地高德调用。",
        "`7 (室内导航/Indoor Navigation)` 用于场景图导航主线步骤，与 `6` 配对下发到 ROS。",
    ]
    return "\n".join(lines)


def utc_now_iso() -> str:
    """Return an ISO8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


def utc_from_timestamp(timestamp: float | int | None) -> str:
    """Convert a Unix timestamp to ISO8601 UTC, falling back to now."""
    if timestamp is None:
        return utc_now_iso()
    try:
        return datetime.fromtimestamp(float(timestamp), timezone.utc).isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        return utc_now_iso()


class FlightTaskStep(BaseModel):
    """A single VLA-facing task step."""

    id: str = Field(default_factory=lambda: f"step_{uuid4().hex}")
    task_id: int = Field(default=DEFAULT_FLIGHT_TASK_ID)
    string: str
    title: str | None = None
    destination: str | None = None
    tool_name: str | None = None
    tool_input: dict[str, str | int | float | bool | None | list | dict] = Field(
        default_factory=dict
    )
    replan_instruction: str | None = None
    status: FlightStepStatus = "pending"
    detail: str | None = None
    started_at: str | None = None
    finished_at: str | None = None

    @field_validator("task_id", mode="before")
    @classmethod
    def _coerce_task_id(cls, value: int | str | None) -> int:
        return normalize_flight_task_id(value)

    @model_validator(mode="after")
    def _fill_title(self) -> "FlightTaskStep":
        self.task_id = resolve_flight_task_id(
            self.task_id,
            string=self.string,
            title=self.title,
        )
        if not self.title:
            self.title = self.string
        return self


class FlightSession(BaseModel):
    """Mutable execution state for a stepwise flight plan."""

    id: str = Field(default_factory=lambda: f"flight_{uuid4().hex}")
    chat_id: str
    plan_approval_request_id: str | None = None
    original_user_query: str | None = None
    title: str
    goal: str
    steps: list[FlightTaskStep] = Field(default_factory=list)
    status: FlightSessionStatus = "draft"
    current_step_index: int | None = None
    auto_advance: bool = True
    auto_replan_count: int = 0
    language: str = "zh"
    navigation_mode: Literal["indoor", "outdoor"] = "indoor"
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    last_event: str | None = None
    last_error: str | None = None


class FlightTaskEnvelope(BaseModel):
    """Internal CoPaw payload translated into a ROS AgentPrompt message."""

    flight_session_id: str
    chat_id: str
    step_id: str
    task_id: int
    string: str
    title: str
    sent_at: str = Field(default_factory=utc_now_iso)

    @field_validator("task_id", mode="before")
    @classmethod
    def _coerce_task_id(cls, value: int | str | None) -> int:
        return normalize_flight_task_id(value)

    @model_validator(mode="after")
    def _normalize_task_id(self) -> "FlightTaskEnvelope":
        self.task_id = resolve_flight_task_id(
            self.task_id,
            string=self.string,
            title=self.title,
        )
        return self

    @property
    def prompt(self) -> str:
        return self.string

    @property
    def ros_task_ids(self) -> list[int]:
        return [get_ros_task_wire_id(self.task_id)]


class FlightStatusEvent(BaseModel):
    """Normalized execution-status event consumed by FlightService."""

    model_config = ConfigDict(extra="allow")

    flight_session_id: str | None = None
    chat_id: str | None = None
    step_id: str | None = None
    task_id: int | None = None
    status: FlightEventStatus = "done"
    detail: str | None = None
    received_at: str = Field(default_factory=utc_now_iso)
    raw_payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("task_id", mode="before")
    @classmethod
    def _coerce_task_id(cls, value: int | str | None) -> int | None:
        if value is None or value == "":
            return None
        return normalize_flight_task_id(value)

    @model_validator(mode="after")
    def _normalize_fields(self) -> "FlightStatusEvent":
        if self.task_id is not None:
            self.task_id = normalize_flight_task_id(self.task_id)
        self.received_at = self.received_at or utc_now_iso()
        return self


class FlightTaskLogEntry(BaseModel):
    """One drone-side log callback, which can be normalized into a status event."""

    model_config = ConfigDict(extra="allow")

    timestamp: float | None = None
    task_type: str | None = None
    task_name: str | None = None
    prompt: str | None = None
    task_id: int | None = None
    status: str | None = None
    success: bool | None = None
    frame_id: str | None = None
    target_pose: list[float] | None = None
    object_name: str | None = None
    object_pose: list[float] | None = None
    offset_pose: list[float] | None = None
    odom_pose: list[float] | None = None

    @property
    def received_at(self) -> str:
        return utc_from_timestamp(self.timestamp)

    @property
    def copaw_step_identity(self) -> tuple[str, str] | None:
        return parse_copaw_frame_id(self.frame_id)

    @property
    def detail_text(self) -> str:
        extra = getattr(self, "__pydantic_extra__", None) or {}
        raw_record = extra.get("record")
        if isinstance(raw_record, dict):
            return json.dumps(raw_record, ensure_ascii=False)
        return json.dumps(self.model_dump(mode="json"), ensure_ascii=False)

    def _infer_task_name(self) -> int:
        for candidate in (self.task_name, self.task_type):
            normalized = try_parse_flight_task_id(candidate)
            if normalized is not None:
                return normalized
        return normalize_flight_task_id(self.task_id)

    def infer_status(self) -> FlightEventStatus:
        extra = getattr(self, "__pydantic_extra__", None) or {}

        for value in (self.success, extra.get("success"), extra.get("ok")):
            if isinstance(value, bool):
                return "done" if value else "fail"

        for value in (
            self.status,
            extra.get("status"),
            extra.get("state"),
            extra.get("result"),
        ):
            if not isinstance(value, str):
                continue
            normalized = value.strip().lower()
            if normalized in {
                "fail",
                "failed",
                "error",
                "timeout",
                "cancelled",
                "canceled",
                "aborted",
            }:
                return "fail"
            if normalized in {
                "running",
                "executing",
                "processing",
                "in_progress",
                "pending",
            }:
                return "running"
            if normalized in {
                "done",
                "success",
                "succeeded",
                "completed",
                "finished",
                "ok",
            }:
                return "done"

        lowered_detail = self.detail_text.lower()
        failure_markers = (
            '"success": false',
            '"ok": false',
            "failed",
            "error",
            "timeout",
            "cancel",
            "abort",
            "exception",
            "traceback",
        )
        if any(marker in lowered_detail for marker in failure_markers):
            return "fail"

        running_markers = (
            '"status": "running"',
            '"state": "running"',
            "executing",
            "in_progress",
            "processing",
        )
        if any(marker in lowered_detail for marker in running_markers):
            return "running"

        return "done"

    def to_status_event(self) -> FlightStatusEvent:
        identity = self.copaw_step_identity
        flight_session_id, step_id = identity if identity is not None else (None, None)

        return FlightStatusEvent(
            flight_session_id=flight_session_id,
            step_id=step_id,
            task_id=self._infer_task_name(),
            status=self.infer_status(),
            detail=self.detail_text,
            received_at=self.received_at,
            raw_payload=self.model_dump(mode="json"),
        )
