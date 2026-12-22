# -*- coding: utf-8 -*-
"""Planning helpers for plan-confirm interaction mode."""
from __future__ import annotations

import json
import logging
import os
import re
import asyncio
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Iterator, Literal, NamedTuple, cast
from uuid import uuid4

from agentscope.message import Msg, TextBlock
from pydantic import BaseModel, Field, ValidationError, field_validator

from ...agents.model_factory import create_model_and_formatter
from ...agents.prompt import (
    build_followup_replanning_prompt_from_working_dir,
    build_plan_review_prompt_from_working_dir,
    build_planning_mode_prompt_from_working_dir,
    build_planning_strict_format_prompt_from_working_dir,
    build_safety_judge_prompt_from_working_dir,
    build_safety_prompt_from_working_dir,
    build_system_prompt_from_working_dir,
)
from ..channels.schema import DEFAULT_CHANNEL
from .ephemeral_context import strip_runtime_header_from_text
from . import plan_mode_logging
from . import execution_flow_logging
from .planning_scene_graph_navigation import (
    ensure_scene_graph_navigation_chain,
)
from .planning_debug_dump import write_planning_debug_dump

from agentscope_runtime.engine.schemas.agent_schemas import (
    AgentRequest,
    DataContent,
    McpApprovalRequest,
    Message,
    MessageType,
    TextContent,
)
from ...flight.models import (
    DEFAULT_FLIGHT_TASK_ID,
    DEFAULT_HOVER_DURATION_SECONDS,
    EXPLORATION_FLIGHT_TASK_ID,
    FINISH_VIDEO_OBSERVATION_TOOL_NAME,
    MAP_SEARCH_FLIGHT_TASK_ID,
    OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
    START_VIDEO_OBSERVATION_TOOL_NAME,
    INDOOR_NAVIGATION_FLIGHT_TASK_ID,
    TRACKING_FLIGHT_TASK_ID,
    TOOL_FLIGHT_TASK_ID,
    VQA_FLIGHT_TASK_ID,
    build_hover_command,
    build_ros_task_capability_guide,
    get_flight_task_display_name,
    is_hover_command_text,
    is_navigation_command_text,
    is_tracking_command_text,
    normalize_flight_task_id,
    parse_hover_duration_seconds,
    resolve_flight_task_id,
)
from ...flight.exec_tools import (
    EXEC_ANSWER_TOOL_NAME,
    is_exec_dispatchable_tool,
    is_exec_tool_name,
    normalize_exec_control_name,
    validate_exec_tool_call,
)

logger = logging.getLogger(__name__)
beijing_tz = timezone(timedelta(hours=8))


def _beijing_time_str() -> str:
    return datetime.now(beijing_tz).strftime("%Y-%m-%d %H:%M:%S")

PLAN_APPROVAL_BLOCK_TYPE = "copaw_plan_approval"
PLAN_TOOL_NAME = "execution_plan"
PLAN_SERVER_LABEL = "copaw"
PLAN_STATUS_PENDING = "pending"
_PLAN_APPROVAL_DEMO_MODE_ENV = "COPAW_PLAN_APPROVAL_DEMO_MODE"
_DEFAULT_VLA_TASK_ID = DEFAULT_FLIGHT_TASK_ID
_EXPLORATION_TASK_ID = EXPLORATION_FLIGHT_TASK_ID
_EXPLORATION_OBJECT_COMMAND_PATTERN = r"(?:Find|Search|Count)(?: the)? (.+)"
_LEGACY_EXPLORATION_OBJECT_COMMAND_PATTERN = r"(?:Exploration|Explore) the (.+)"
_EXPLORATION_ENVIRONMENT_COMMAND_PATTERN = r"Explore the (?:entire )?environment"
_EXPLORATION_ENVIRONMENT_COMMAND = "Explore the environment"

def _is_truthy_env(name: str, default: str = "false") -> bool:
    raw = os.environ.get(name, default)
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}
_TRACKING_COMMAND_PATTERN = r"(?:Track|Follow)(?: the)? (.+)"
_VISION_TOOL_NAMES = {
    "vision_analyze",
    "analyze_current_camera",
    "capture_ros_mission",
    "summary_video",
}
_OBSERVATION_SESSION_START_TOOL_NAMES = {
    START_VIDEO_OBSERVATION_TOOL_NAME,
}
_OBSERVATION_SESSION_FINISH_TOOL_NAMES = {
    FINISH_VIDEO_OBSERVATION_TOOL_NAME,
}
_NAVIGATION_TOOL_NAMES = {
    "amap_navigation",
    "search_map",
    "map_navigation",
}


def _map_search_scene_nav_prompt(
    *,
    title: str,
    details: str,
    tool_input: dict[str, Any],
    string: str,
) -> str:
    """Build NL prompt for remote MAP_SEARCH (task_id=6); params come from tool_input."""
    parts: list[str] = []
    t = (title or "").strip()
    if t and not _is_raw_tool_step_text(t):
        parts.append(t)
    s = (string or "").strip()
    nav_names_lower = {x.lower() for x in _NAVIGATION_TOOL_NAMES}
    if (
        s
        and not _is_raw_tool_step_text(s)
        and s.lower() not in nav_names_lower
    ):
        if s != t:
            parts.append(s)
    dest = str(
        tool_input.get("destination")
        or tool_input.get("keyword")
        or tool_input.get("query")
        or tool_input.get("name")
        or ""
    ).strip()
    combined = "。".join(parts)
    if dest and dest not in combined:
        parts.append(f"检索目标：{dest}")
    md = tool_input.get("max_distance")
    if md is not None:
        try:
            mdf = float(md)
            md_str = str(int(mdf)) if mdf.is_integer() else f"{mdf:g}"
        except (TypeError, ValueError):
            md_str = str(md)
        parts.append(f"范围约 {md_str} 米")
    si = str(tool_input.get("search_instruction") or "").strip()
    if si:
        parts.append(si)
    loc = str(tool_input.get("location") or "").strip()
    if loc:
        parts.append(f"参考位置：{loc}")
    out = "。".join(p for p in parts if p)
    if not out.strip():
        det = (details or "").strip()
        if det:
            return det
        return "场景图地图检索"
    return out


_PSEUDO_FLIGHT_TOOL_NAMES = {
    "flight",
    "vla",
    "flight_action",
    "vla_action",
}
_QUERY_BRANCH_START_RE = re.compile(
    r"(?:如果|若|要是|假如|否则|不然|\bif\b|\botherwise\b)",
    re.IGNORECASE,
)
_ELSE_BRANCH_START_RE = re.compile(r"^(?:否则|不然|\botherwise\b)", re.IGNORECASE)
_RUNTIME_BATTERY_HEADER_RE = re.compile(
    r"^\[RUNTIME_CTX\][^\n]*?当前无人机电量[:：]\s*(?P<value>未知|unknown|[\d.]+)\s*(?:V|v)?",
    re.IGNORECASE,
)
_RUNTIME_MANUAL_VIDEO_PATH_RE = re.compile(
    r"(?:当前会话(?:最近)?手动录制视频路径|当前会话正在手动录制第一视角视频，固定路径)[:：]\s*(?P<path>/\S+?\.mp4)",
    re.IGNORECASE,
)
_BATTERY_CONDITION_CLAUSE_RE = re.compile(
    r"^(?:(?:当前|现在|目前|current|now)\s*)?"
    r"(?:(?:你(?:的)?|无人机(?:的)?|飞机(?:的)?|the\s+)?(?:drone|uav|aircraft)?\s*)?"
    r"(?:(?:当前|现在|目前|current|now)\s*)?"
    r"(?P<field>电量|电压|battery|voltage)\s*"
    r"(?P<op><=|>=|<|>|低于|小于|少于|不足|不高于|不超过|高于|大于|超过|不低于|不少于|至少|最少|至多|最多|等于|=|"
    r"below|less\s+than|lower\s+than|under|above|greater\s+than|higher\s+than|over|at\s+least|at\s+most)\s*"
    r"(?P<threshold>\d+(?:\.\d+)?)\s*(?P<unit>%|％|percent|伏特?|V|v)?$",
    re.IGNORECASE,
)
_REPORTING_OUTCOME_HINTS = (
    "告诉我",
    "告知我",
    "回答我",
    "回复我",
    "说明",
    "明确说",
    "明确回答",
    "说出",
    "给出",
    "统计",
    "数一下",
    "数出",
    "报一下",
    "汇报",
    "how many",
    "tell me",
    "report",
    "answer",
)
_RELATIVE_OBSERVATION_TARGET_MARKERS = (
    "后方",
    "后面",
    "身后",
    "对面",
    "旁边",
    "左侧",
    "右侧",
    "左边",
    "右边",
    "前方",
    "前面",
)
_COUNTING_OUTCOME_HINTS = (
    "多少",
    "几",
    "总数",
    "人数",
    "数量",
    "数一数",
    "数一下",
    "有几个",
    "有多少个",
    "统计数量",
    "count",
    "number of",
    "how many",
    "cnt",
)
_ACTION_OUTCOME_HINTS = (
    "查询",
    "查一下",
    "查下",
    "获取天气",
    "天气",
    "返回起点",
    "返回原点",
    "返回之前",
    "原路返回",
    "回到",
    "前进",
    "后退",
    "左转",
    "右转",
    "转向",
    "进入",
    "飞到",
    "导航",
    "起飞",
    "降落",
    "跟踪",
    "追踪",
    "执行",
    "调用",
    "tool[",
    "get_weather",
    "return to",
    "move ",
    "turn ",
    "navigate",
    "enter ",
    "takeoff",
    "landing",
    "track ",
    "follow ",
    "weather",
)
_FULL_PROCESS_RECORDING_MARKERS = (
    "全程",
    "全过程",
    "整个过程",
    "从开始到结束",
    "一路",
    "throughout",
    "whole process",
    "entire process",
    "from start to finish",
)
_RECORDING_REQUEST_MARKERS = (
    "录制",
    "录像",
    "视频",
    "record",
    "video",
)
_RETURN_REPLAN_MARKERS = (
    "返回",
    "回去",
    "回来",
    "回到",
    "原路返回",
    "return",
    "go back",
    "come back",
)
_WEATHER_REPLAN_MARKERS = (
    "天气",
    "weather",
    "get_weather",
)
_MAP_REPLAN_MARKERS = (
    "地图",
    "导航",
    "poi",
    "map",
    "navigate",
    "navigation",
    "amap_navigation",
)
_LOOK_AROUND_REPLAN_MARKERS = (
    "环顾四周",
    "环视四周",
    "看一圈",
    "look around",
    "scan the surroundings",
)
_TRACKING_REPLAN_MARKERS = (
    "跟踪",
    "跟随",
    "追踪",
    "track",
    "follow",
)
_HOVER_REPLAN_MARKERS = (
    "悬停",
    "等待",
    "hover",
    "hold position",
)
PlanningPreviewKind = Literal["status", "text", "reasoning"]
PlanningPreviewCallback = Callable[
    [PlanningPreviewKind, str],
    Awaitable[None],
]


class _ReachCommandMatch(NamedTuple):
    relation: Literal["front", "left", "right", "target"]
    target: str
    distance_m: str | None = None


def _translate_lr(direction: str) -> str:
    return "左" if direction.lower() == "left" else "右"


def _render_prompt_template(
    template: str,
    **replacements: str | int | float,
) -> str:
    """Render lightweight prompt placeholders without touching JSON braces."""
    rendered = template
    for key, value in replacements.items():
        rendered = rendered.replace(f"<<{key}>>", str(value))
    return rendered


def _translate_move_direction(direction: str) -> str:
    mapping = {
        "forward": "前",
        "backward": "后",
        "left": "左",
        "right": "右",
    }
    return mapping.get(direction.lower(), direction)


def _build_exploration_command(
    target: str,
    *,
    pure_environment: bool = False,
) -> str:
    normalized_target = re.sub(r"\s+", " ", (target or "").strip())
    if (
        pure_environment
        or not normalized_target
        or normalized_target == "target object"
        or _is_environment_like_target(normalized_target)
    ):
        return _EXPLORATION_ENVIRONMENT_COMMAND
    if normalized_target.lower().startswith("the "):
        return f"Find {normalized_target}".strip()
    if _contains_cjk(normalized_target):
        return f"Find {normalized_target}".strip()
    return f"Find the {normalized_target}".strip()


def _resolve_plan_task_id(
    task_id: int | str | None,
    *,
    string: str = "",
    title: str = "",
    user_query: str = "",
) -> int:
    return resolve_flight_task_id(
        task_id if task_id is not None else _DEFAULT_VLA_TASK_ID,
        string=string,
        title=title,
        literal_explore=_contains_literal_explore(user_query),
    )


def _format_hover_duration_seconds(duration_seconds: float) -> str:
    return str(int(duration_seconds)) if float(duration_seconds).is_integer() else f"{duration_seconds:g}"


def _translate_vla_command_for_display(command: str) -> str:
    text = (command or "").strip()
    if not text:
        return text

    normalized = re.sub(r"\s+", " ", text).strip()

    exact_map = {
        "takeoff": "起飞",
        "landing": "降落",
        "emergency stop": "急停",
        "look around": "环顾四周",
        "return to previous location": "返回上一位置",
        "return to origin": "返回起点",
    }
    exact = exact_map.get(normalized.lower())
    if exact:
        return exact

    if is_navigation_command_text(normalized):
        return "智能导航"

    if normalized.startswith("探索"):
        return normalized

    if normalized.startswith("搜索"):
        return normalized

    if normalized.startswith("寻找"):
        return normalized

    hover_duration = parse_hover_duration_seconds(normalized)
    if hover_duration is not None:
        return f"保持悬停{_format_hover_duration_seconds(hover_duration)}秒"

    tracking_match = re.fullmatch(
        _TRACKING_COMMAND_PATTERN,
        normalized,
        re.IGNORECASE,
    )
    if tracking_match:
        verb = normalized.split(" ", 1)[0].lower()
        prefix = "跟随" if verb == "follow" else "跟踪"
        return f"{prefix}{tracking_match.group(1).strip()}"

    if re.fullmatch(_EXPLORATION_ENVIRONMENT_COMMAND_PATTERN, normalized, re.IGNORECASE):
        return "探索环境"

    search_match = re.fullmatch(
        r"Search(?: the)? (.+)",
        normalized,
        re.IGNORECASE,
    )
    if search_match:
        return f"搜索{search_match.group(1).strip()}"

    find_match = re.fullmatch(
        r"Find(?: the)? (.+)",
        normalized,
        re.IGNORECASE,
    )
    if find_match:
        return f"寻找{find_match.group(1).strip()}"

    exploration_match = re.fullmatch(
        _LEGACY_EXPLORATION_OBJECT_COMMAND_PATTERN,
        normalized,
        re.IGNORECASE,
    )
    if exploration_match:
        return f"探索{exploration_match.group(1).strip()}"

    turn_match = re.fullmatch(
        r"Turn (left|right) (\d+(?:\.\d+)?) degrees",
        normalized,
        re.IGNORECASE,
    )
    if turn_match:
        direction, degrees = turn_match.groups()
        return f"原地向{_translate_lr(direction)}转{degrees}度"

    move_match = re.fullmatch(
        r"Move (forward|backward|left|right) (\d+(?:\.\d+)?) meters",
        normalized,
        re.IGNORECASE,
    )
    if move_match:
        direction, dist = move_match.groups()
        return f"向{_translate_move_direction(direction)}移动{dist}米"

    angled_move_match = re.fullmatch(
        r"Move (\d+(?:\.\d+)?) meters (forward|backward) and to the (left|right) at a (\d+(?:\.\d+)?)-degree angle",
        normalized,
        re.IGNORECASE,
    )
    if angled_move_match:
        dist, primary, lateral, angle = angled_move_match.groups()
        return (
            f"以{angle}度角向{_translate_move_direction(primary)}"
            f"并向{_translate_move_direction(lateral)}移动{dist}米"
        )

    clock_move_match = re.fullmatch(
        r"Move (\d+(?:\.\d+)?) meters towards the (\d{1,2}) o'clock direction",
        normalized,
        re.IGNORECASE,
    )
    if clock_move_match:
        dist, hour = clock_move_match.groups()
        return f"向{hour}点钟方向移动{dist}米"

    reach_front_no_dist_match = re.fullmatch(
        r"Reach in front of the (.+)",
        normalized,
        re.IGNORECASE,
    )
    if reach_front_no_dist_match:
        return f"飞到{reach_front_no_dist_match.group(1).strip()}前方"

    reach_front_match = re.fullmatch(
        r"Reach (\d+(?:\.\d+)?) meters in front of the (.+)",
        normalized,
        re.IGNORECASE,
    )
    if reach_front_match:
        dist, obj = reach_front_match.groups()
        return f"飞到{obj.strip()}前方{dist}米处"

    reach_side_no_dist_match = re.fullmatch(
        r"Reach the (right|left) side of the (.+)",
        normalized,
        re.IGNORECASE,
    )
    if reach_side_no_dist_match:
        side, obj = reach_side_no_dist_match.groups()
        return f"飞到{obj.strip()}{_translate_lr(side)}侧"

    reach_side_match = re.fullmatch(
        r"Reach (?:"
        r"(\d+(?:\.\d+)?) meters to the (right|left) side of the (.+)"
        r"|the (right|left) side of the (.+)"
        r")",
        normalized,
        re.IGNORECASE,
    )
    if reach_side_match:
        dist, side_with_dist, obj_with_dist, side_plain, obj_plain = reach_side_match.groups()
        side = side_with_dist or side_plain
        obj = obj_with_dist or obj_plain
        if dist:
            return f"飞到{obj.strip()}{_translate_lr(side)}侧{dist}米处"
        return f"飞到{obj.strip()}{_translate_lr(side)}侧"

    simple_reach_match = re.fullmatch(
        r"Reach the (.+)",
        normalized,
        re.IGNORECASE,
    )
    if simple_reach_match:
        return f"飞到{simple_reach_match.group(1).strip()}"

    return_match = re.fullmatch(r"Return to (.+)", normalized, re.IGNORECASE)
    if return_match:
        return f"返回{return_match.group(1).strip()}"

    enter_match = re.fullmatch(
        r"Enter the room through (?:the )?(.+)",
        normalized,
        re.IGNORECASE,
    )
    if enter_match:
        return f"从{enter_match.group(1).strip()}进入房间"

    return text


def _contains_cjk(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def _contains_ascii_word(text: str) -> bool:
    return bool(re.search(r"[A-Za-z]", text or ""))


def _user_query_prefers_chinese_display(user_query: str) -> bool:
    clean_query = strip_runtime_header_from_text(user_query).strip()
    return _contains_cjk(clean_query)


def _normalize_query_target_text(
    text: str,
    *,
    relation: str | None = None,
) -> str:
    target = re.split(
        r"(?:，|。|！|？|!|\?|；|;|然后|再|并且|并|同时|之后|以后|\s+and\s+|\s+then\s+)",
        text,
        maxsplit=1,
    )[0].strip()
    while True:
        updated = target
        updated = re.sub(
            r"^(?:请|先|再|直接|帮我|帮忙|一下|去|到|前往|飞到|飞往|导航到|导航至)+",
            "",
            updated,
        ).strip()
        updated = re.sub(
            r"^(?:离我最近的|离当前位置最近的|附近最近的|最近的|就近的|附近的|周边的|周围的|旁边的|附近|周边|周围|旁边)(?:那个|这个|那台|这台|那辆|这辆|那架|这架|那扇|这扇|那张|这张)?",
            "",
            updated,
        ).strip()
        updated = re.sub(
            r"^(?:那个|这个|那台|这台|那辆|这辆|那架|这架|那扇|这扇|那张|这张|目标)",
            "",
            updated,
        ).strip()
        updated = re.sub(
            r"^(?:一辆|一台|一个|一架|一扇|一张|一只|一棵|一把)",
            "",
            updated,
        ).strip()
        if updated == target:
            break
        target = updated

    if relation == "front":
        target = re.sub(r"(?:的)?(?:前方|前面|正前方|前侧)$", "", target).strip()
    elif relation == "left":
        target = re.sub(r"(?:的)?(?:左侧|左边|左手边)$", "", target).strip()
    elif relation == "right":
        target = re.sub(r"(?:的)?(?:右侧|右边|右手边)$", "", target).strip()
    else:
        target = re.sub(r"(?:的位置|位置|附近|那里|那边|这边|处)$", "", target).strip()

    return target


def _extract_contextual_target_from_user_query(
    user_query: str,
    *,
    relation: str | None = None,
) -> str | None:
    clean_query = strip_runtime_header_from_text(user_query).strip()
    if not _contains_cjk(clean_query):
        return None

    patterns = [
        r"(?:导航到|导航至|飞到|飞往|前往|去往|去到|到达|到|靠近|接近)(?P<target>[^，。！？!?；;]+)",
        r"(?:找到|找出|发现|寻找|查找|搜索|搜到|找)(?P<target>[^，。！？!?；;]+)",
        r"(?:观察|查看|看看)(?P<target>[^，。！？!?；;]+)",
        r"(?:跟踪|跟随|追踪|跟着)(?P<target>[^，。！？!?；;]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, clean_query)
        if not match:
            continue
        target = _normalize_query_target_text(
            match.group("target").strip(),
            relation=relation,
        )
        if target and _contains_cjk(target):
            return target

    explore_target = _extract_exploration_target(clean_query)
    explore_target = _normalize_query_target_text(
        explore_target,
        relation=relation,
    )
    if explore_target and _contains_cjk(explore_target):
        return explore_target
    return None


def _build_contextual_display_title(
    command: str,
    user_query: str,
    *,
    task_id: int | None = None,
) -> str:
    normalized = re.sub(r"\s+", " ", (command or "").strip())
    if _user_query_prefers_chinese_display(user_query) and (
        task_id in {
            OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
            INDOOR_NAVIGATION_FLIGHT_TASK_ID,
        }
        or is_navigation_command_text(normalized)
    ):
        target = (
            _extract_contextual_target_from_user_query(user_query)
            or _extract_action_target_from_text(normalized)
        )
        if target:
            if task_id == OUTDOOR_NAVIGATION_FLIGHT_TASK_ID:
                return f"GPS导航到{target}"
            if task_id == INDOOR_NAVIGATION_FLIGHT_TASK_ID:
                return f"智能导航到{target}"
            return f"导航到{target}"

    fallback = _translate_vla_command_for_display(normalized)
    if not _user_query_prefers_chinese_display(user_query):
        return fallback

    is_explicit_exploration_prompt = bool(
        re.fullmatch(_EXPLORATION_OBJECT_COMMAND_PATTERN, normalized, re.IGNORECASE)
        or re.fullmatch(_LEGACY_EXPLORATION_OBJECT_COMMAND_PATTERN, normalized, re.IGNORECASE)
        or re.fullmatch(_EXPLORATION_ENVIRONMENT_COMMAND_PATTERN, normalized, re.IGNORECASE)
    )
    if not _contains_ascii_word(fallback) and not (
        task_id == _EXPLORATION_TASK_ID and is_explicit_exploration_prompt
    ):
        return fallback

    reach_match = _parse_reach_command(normalized)
    if reach_match is not None:
        relation = (
            reach_match.relation
            if reach_match.relation in {"front", "left", "right"}
            else None
        )
        target = _extract_contextual_target_from_user_query(
            user_query,
            relation=relation,
        )
        if target:
            template = {
                "front": "飞到{target}前方",
                "left": "飞到{target}左侧",
                "right": "飞到{target}右侧",
                "target": "飞到{target}",
            }[reach_match.relation]
            return template.format(target=target)

    patterns: list[tuple[str, str | None, str]] = []
    if task_id == _EXPLORATION_TASK_ID:
        patterns.extend(
            [
                (_EXPLORATION_OBJECT_COMMAND_PATTERN, None, "探索{target}"),
                (_LEGACY_EXPLORATION_OBJECT_COMMAND_PATTERN, None, "探索{target}"),
            ],
        )
    else:
        patterns.extend(
            [
                (r"Find(?: the)? (.+)", None, "寻找{target}"),
                (r"Search(?: the)? (.+)", None, "搜索{target}"),
            ],
        )
    patterns.extend(
        [
            (_TRACKING_COMMAND_PATTERN, None, "跟踪{target}"),
            (r"Enter the room through (?:the )?(.+)", None, "从{target}进入房间"),
        ],
    )

    for pattern, relation, template in patterns:
        if not re.fullmatch(pattern, normalized, re.IGNORECASE):
            continue
        target = _extract_contextual_target_from_user_query(
            user_query,
            relation=relation,
        )
        if target:
            return template.format(target=target)

    return fallback


def _normalize_hover_plan_step(step: PlanStep) -> PlanStep:
    candidate = (step.string or "").strip() or (step.title or "").strip()
    hover_duration = parse_hover_duration_seconds(candidate)
    if hover_duration is None:
        return step

    hover_command = build_hover_command(hover_duration)
    return PlanStep(
        title=_translate_vla_command_for_display(hover_command),
        details=step.details,
        task_id=step.task_id,
        string=hover_command,
        resolved_string=step.resolved_string,
        tool_name=step.tool_name,
        tool_input=dict(step.tool_input or {}),
    )


def _parse_reach_command(command: str | None) -> _ReachCommandMatch | None:
    normalized = re.sub(r"\s+", " ", (command or "").strip())
    if not normalized:
        return None

    front_patterns: tuple[tuple[str, int, int | None], ...] = (
        (r"Reach (\d+(?:\.\d+)?) meters in front of the (.+)", 2, 1),
        (r"Reach in front of the (.+)", 1, None),
    )
    for pattern, target_group, distance_group in front_patterns:
        match = re.fullmatch(pattern, normalized, re.IGNORECASE)
        if match:
            return _ReachCommandMatch(
                relation="front",
                target=match.group(target_group).strip(),
                distance_m=(
                    match.group(distance_group).strip()
                    if distance_group is not None
                    else None
                ),
            )

    side_patterns: tuple[tuple[str, int, int, int | None], ...] = (
        (
            r"Reach (\d+(?:\.\d+)?) meters to the (right|left) side of the (.+)",
            2,
            3,
            1,
        ),
        (
            r"Reach the (right|left) side of the (.+)",
            1,
            2,
            None,
        ),
    )
    for pattern, relation_group, target_group, distance_group in side_patterns:
        match = re.fullmatch(pattern, normalized, re.IGNORECASE)
        if match:
            return _ReachCommandMatch(
                relation=cast(Literal["left", "right"], match.group(relation_group).strip().lower()),
                target=match.group(target_group).strip(),
                distance_m=(
                    match.group(distance_group).strip()
                    if distance_group is not None
                    else None
                ),
            )

    plain_match = re.fullmatch(
        r"Reach the (.+)",
        normalized,
        re.IGNORECASE,
    )
    if plain_match:
        return _ReachCommandMatch(
            relation="target",
            target=plain_match.group(1).strip(),
            distance_m=None,
        )
    return None


def _canonicalize_look_around_command(command: str | None) -> str | None:
    normalized = re.sub(r"\s+", " ", (command or "").strip()).lower()
    if normalized in {"look around", "环顾四周", "环视四周"}:
        return "look around"
    return None


def _is_full_rotation_turn_command(command: str | None) -> bool:
    normalized = re.sub(r"\s+", " ", (command or "").strip()).lower()
    if not normalized:
        return False
    return bool(
        re.fullmatch(
            r"turn(?: to)?(?: the)? (?:left|right)\s+360\s*degrees?",
            normalized,
        )
    )


def _query_requests_look_around(user_query: str) -> bool:
    normalized = re.sub(
        r"\s+",
        " ",
        strip_runtime_header_from_text(user_query).strip(),
    ).lower()
    if not normalized:
        return False
    return any(
        marker in normalized
        for marker in (
            "look around",
            "scan the surroundings",
            "check the nearby area",
            "环顾四周",
            "环视四周",
            "看一圈周围",
            "看一圈周边",
            "看看周围",
            "看看周边",
            "看一下周边",
            "看下周边",
        )
    )


def _normalize_look_around_plan_step(
    step: PlanStep,
    *,
    user_query: str = "",
) -> PlanStep:
    canonical = _canonicalize_look_around_command(step.string) or _canonicalize_look_around_command(
        step.title
    )
    if canonical is None and _query_requests_look_around(user_query):
        if _is_full_rotation_turn_command(step.string) or _is_full_rotation_turn_command(
            step.title
        ):
            canonical = "look around"
    if canonical is None:
        return step

    return PlanStep(
        title=_translate_vla_command_for_display(canonical),
        details=step.details,
        task_id=step.task_id,
        string=canonical,
        resolved_string=step.resolved_string,
        tool_name=step.tool_name,
        tool_input=dict(step.tool_input or {}),
        replan_instruction=step.replan_instruction,
    )


class PlanStep(BaseModel):
    """A single execution plan step."""

    title: str
    details: str = ""
    task_id: int = _DEFAULT_VLA_TASK_ID
    destination: str = ""
    string: str = ""
    resolved_string: str = ""
    tool_name: str | None = None
    tool_input: dict[str, Any] = Field(default_factory=dict)
    replan_instruction: str = ""

    @field_validator("task_id", mode="before")
    @classmethod
    def _coerce_task_id(cls, value: int | str | None) -> int:
        return normalize_flight_task_id(value)


class ExecutionPlan(BaseModel):
    """Structured execution plan returned by the planner."""

    title: str
    goal: str
    steps: list[PlanStep] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    requires_confirmation: bool = True


class SafetyAssessment(BaseModel):
    """Safety gate result for a user flight request."""

    safe: bool = True
    reason: str = ""


class PlanningDecision(BaseModel):
    """Unified planning result that may either refuse or return a plan."""

    safe: bool = True
    route: Literal["reject", "answer", "plan"] | None = None
    reason: str = ""
    answer: str = ""
    plan: ExecutionPlan | None = None


class DirectAnswerPlanningResponse(Exception):
    """Raised when the planner returns a direct user-facing answer."""

    def __init__(self, answer: str) -> None:
        self.answer = str(answer or "").strip()
        super().__init__(self.answer)


class UnsafePlanningRequestError(Exception):
    """Raised when the merged planning request is rejected for safety."""

    def __init__(self, reason: str) -> None:
        self.reason = str(reason or "").strip() or "该请求存在安全风险，我不能为此生成飞行计划。"
        super().__init__(self.reason)


class PendingPlan(BaseModel):
    """Pending execution plan stored in chat meta."""

    approval_request_id: str
    original_user_query: str
    plan: ExecutionPlan
    status: Literal["pending"] = PLAN_STATUS_PENDING
    created_at: str
    channel: str = DEFAULT_CHANNEL
    last_revision_reason: str | None = None


class RuntimeBatteryConditionDecision(NamedTuple):
    """Runtime decision derived from a battery-threshold conditional query."""

    resolved_query: str | None
    direct_answer: str | None


class ApprovalDecision(BaseModel):
    """Approval response parsed from the runtime request."""

    approve: bool
    approval_request_id: str
    reason: str | None = None


def is_plan_confirm_enabled(
    interaction_mode: str,
    channels: list[str],
    channel: str,
) -> bool:
    """Check whether plan-confirm mode applies to the current request."""
    return interaction_mode == "plan_confirm" and channel in channels


def build_plan_payload(pending_plan: PendingPlan, language: str = "zh") -> dict[str, Any]:
    """Build the plan payload rendered by the frontend card.

    Args:
        pending_plan: The pending plan to build payload for
        language: Language code for translation ("zh" or "en")

    Returns:
        Dictionary containing plan data with translated task names
    """
    steps_payload = []
    for step in pending_plan.plan.steps:
        step_dict = step.model_dump(mode="json")
        # Add translated task display name
        step_dict["task_display_name"] = get_flight_task_display_name(step.task_id, language)
        steps_payload.append(step_dict)

    return {
        "title": pending_plan.plan.title,
        "goal": pending_plan.plan.goal,
        "steps": steps_payload,
        "risks": pending_plan.plan.risks,
        "original_user_query": pending_plan.original_user_query,
        "approval_request_id": pending_plan.approval_request_id,
        "last_revision_reason": pending_plan.last_revision_reason,
        "created_at": pending_plan.created_at,
    }


def _looks_like_navigation_placeholder_text(text: str) -> bool:
    normalized = (text or "").strip()
    return normalized.startswith("[") and "\"position\"" in normalized


def _build_demo_markdown_step_title(
    step: PlanStep,
    previous_step: PlanStep | None = None,
) -> str:
    raw_title = (step.title or "").strip()
    raw_string = (step.string or "").strip()
    normalized_task_id = normalize_flight_task_id(step.task_id)
    is_generic_navigation_text = (
        raw_title in {"智能导航", "GPS导航"}
        or raw_string in {"智能导航", "GPS导航"}
        or raw_string.startswith("智能导航")
    )

    if not (
        normalized_task_id in {
            OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
            INDOOR_NAVIGATION_FLIGHT_TASK_ID,
        }
        and (
            _looks_like_navigation_placeholder_text(raw_title)
            or _looks_like_navigation_placeholder_text(raw_string)
            or is_generic_navigation_text
        )
    ):
        return raw_title

    prev_is_map_search = False
    if previous_step is not None:
        if (previous_step.tool_name or "").strip().lower() in _NAVIGATION_TOOL_NAMES:
            prev_is_map_search = True
        elif normalize_flight_task_id(previous_step.task_id) == MAP_SEARCH_FLIGHT_TASK_ID:
            prev_is_map_search = True
    if prev_is_map_search:
        destination = str((previous_step.tool_input or {}).get("destination") or "").strip()
        if destination:
            return f"前往{destination}门口"

    if raw_title and raw_title not in {"智能导航", "GPS导航"}:
        return raw_title
    if (
        raw_string
        and raw_string not in {"智能导航", "GPS导航"}
        and not _looks_like_navigation_placeholder_text(raw_string)
    ):
        return raw_string

    return "前往目标地点"


def build_plan_markdown(pending_plan: PendingPlan) -> str:
    """Render a human-readable markdown plan summary."""
    plan = pending_plan.plan
    demo_mode_enabled = _is_truthy_env(_PLAN_APPROVAL_DEMO_MODE_ENV)
    lines = [
        "我先整理了一份执行计划，请确认后我再开始执行。",
        "",
        f"## {plan.title}",
        "",
        f"目标：{plan.goal}",
        "",
        "步骤：",
    ]

    for idx, step in enumerate(plan.steps, start=1):
        display_title = (
            _build_demo_markdown_step_title(
                step,
                plan.steps[idx - 2] if idx > 1 else None,
            )
            if demo_mode_enabled
            else step.title
        )
        line = f"{idx}. {display_title}"
        if step.details:
            line += f"：{step.details}"
        lines.append(line)

    if plan.risks:
        lines.extend(["", "风险与注意事项："])
        for risk in plan.risks:
            lines.append(f"- {risk}")

    if not demo_mode_enabled:
        lines.extend(
            [
                "",
                "如果你想改计划，请点击「修改计划」并填写修改意见。",
            ],
        )
    return "\n".join(lines)


def build_plan_summary_msg(pending_plan: PendingPlan) -> Msg:
    """Create the summary markdown message shown before approval."""
    return Msg(
        name="Friday",
        role="assistant",
        content=[
            TextBlock(
                type="text",
                text=build_plan_markdown(pending_plan),
            ),
        ],
    )


def build_plan_approval_msg(pending_plan: PendingPlan, language: str = "zh") -> Msg:
    """Create a custom approval message for the runtime adapter."""
    return Msg(
        name="Friday",
        role="assistant",
        content=[
            {
                "type": PLAN_APPROVAL_BLOCK_TYPE,
                "id": pending_plan.approval_request_id,
                "name": PLAN_TOOL_NAME,
                "server_label": PLAN_SERVER_LABEL,
                "arguments": json.dumps(
                    build_plan_payload(pending_plan, language),
                    ensure_ascii=False,
                ),
                "status": PLAN_STATUS_PENDING,
            },
        ],
    )


def build_pending_plan_runtime_message(
    pending_plan: PendingPlan,
    approval_status: Literal["pending", "confirmed", "modified", "cancelled"] = PLAN_STATUS_PENDING,
) -> Message:
    """Create the runtime message used by the approval card."""
    request = McpApprovalRequest(
        id=pending_plan.approval_request_id,
        name=PLAN_TOOL_NAME,
        server_label=PLAN_SERVER_LABEL,
        arguments=json.dumps(
            build_plan_payload(pending_plan),
            ensure_ascii=False,
        ),
    )
    request_payload = request.model_dump(mode="json")
    request_payload["status"] = approval_status
    message = Message(
        id=f"plan_{pending_plan.approval_request_id}",
        type=MessageType.MCP_APPROVAL_REQUEST,
        role="assistant",
    )
    message.add_content(DataContent(data=request_payload))
    return message.completed()


def build_runtime_text_message(
    text: str,
    *,
    role: str = "assistant",
    message_id: str | None = None,
) -> Message:
    """Create a runtime text message."""
    message = Message(
        id=message_id or f"msg_{uuid4().hex}",
        type=MessageType.MESSAGE,
        role=role,
    )
    message.add_content(TextContent(text=text))
    return message.completed()


def build_history_messages_for_pending_plan(
    pending_plan: PendingPlan,
) -> list[Message]:
    """Build synthetic history messages for a pending plan."""
    return [
        build_pending_plan_runtime_message(
            pending_plan,
            approval_status=PLAN_STATUS_PENDING,
        ),
    ]


def build_history_messages_for_plan_state(
    pending_plan: PendingPlan,
    *,
    approval_status: Literal["pending", "confirmed", "modified", "cancelled"] = PLAN_STATUS_PENDING,
    decision_text: str | None = None,
    result_text: str | None = None,
) -> list[Message]:
    """Build synthetic history messages for a plan across pending/resolved states."""
    messages = [
        build_runtime_text_message(
            pending_plan.original_user_query,
            role="user",
            message_id=f"plan_user_{pending_plan.approval_request_id}",
        ),
    ]

    if pending_plan.last_revision_reason:
        messages.append(
            build_runtime_text_message(
                pending_plan.last_revision_reason,
                role="user",
                message_id=f"plan_revision_{pending_plan.approval_request_id}",
            ),
        )

    messages.append(
        build_pending_plan_runtime_message(
            pending_plan,
            approval_status=approval_status,
        ),
    )

    if decision_text:
        messages.append(
            build_runtime_text_message(
                decision_text,
                role="user",
                message_id=f"plan_decision_{pending_plan.approval_request_id}",
            ),
        )

    if result_text:
        messages.append(
            build_runtime_text_message(
                result_text,
                role="assistant",
                message_id=f"plan_result_{pending_plan.approval_request_id}",
            ),
        )

    return messages


def extract_approval_decision(
    request: AgentRequest | None,
) -> ApprovalDecision | None:
    """Extract the last approval response from the runtime request."""
    if request is None or not getattr(request, "input", None):
        return None

    for message in reversed(request.input):
        if getattr(message, "type", None) != MessageType.MCP_APPROVAL_RESPONSE:
            continue
        for content in reversed(getattr(message, "content", None) or []):
            data = getattr(content, "data", None)
            if not isinstance(data, dict):
                continue
            return ApprovalDecision.model_validate(
                {
                    "approve": data.get("approve", False),
                    "approval_request_id": data.get("approval_request_id")
                    or data.get("id"),
                    "reason": data.get("reason"),
                },
            )
    return None


def plan_approval_block_to_runtime_events(
    element: dict[str, Any],
    _message: Message,
    _last: bool,
    _tool_start: bool,
    metadata: dict[str, Any] | None,
    usage: dict[str, Any] | None,
) -> Iterator[Message]:
    """Convert a custom approval block to runtime approval events."""
    message = Message(
        id=f"plan_{element['id']}",
        type=MessageType.MCP_APPROVAL_REQUEST,
        role="assistant",
        metadata=metadata,
        usage=usage,
    )
    request = McpApprovalRequest(
        id=element["id"],
        name=element.get("name") or PLAN_TOOL_NAME,
        server_label=element.get("server_label") or PLAN_SERVER_LABEL,
        arguments=element.get("arguments") or "{}",
    )
    message.add_content(DataContent(data=request.model_dump(mode="json")))
    yield message.completed()


def _build_planning_messages(
    user_query: str,
    *,
    env_context: str,
    system_prompt: str,
    max_steps: int,
    previous_plan: PendingPlan | None = None,
    revision_feedback: str | None = None,
    strict_format: bool = False,
    navigation_mode: str = "indoor",
    flight_mode: bool = True,
) -> list[Msg]:
    safety_prompt = build_safety_prompt_from_working_dir(flight_mode=flight_mode)
    planning_prompt = _render_prompt_template(
        build_planning_mode_prompt_from_working_dir(flight_mode=flight_mode),
        MAX_STEPS=max_steps,
        DEFAULT_HOVER_DURATION_SECONDS=int(DEFAULT_HOVER_DURATION_SECONDS),
        ROS_TASK_ID_GUIDE=build_ros_task_capability_guide(),
    )
    planning_prompt = (
        f"{env_context}\n\n{safety_prompt}\n\n{system_prompt}\n\n{planning_prompt}"
    )

    # 添加导航模式信息
    navigation_mode_text = "户外" if navigation_mode == "outdoor" else "室内"
    planning_prompt += f"\n\n[当前导航模式]: {navigation_mode_text}导航模式"

    if strict_format:
        planning_prompt += (
            "\n请先完成统一预检查：判断请求是否应拒绝、是否只需直接回答、"
            "还是需要生成执行计划。"
            "\n只有当请求安全且确实需要飞行动作、观察步骤或工具步骤时，"
            "才输出 `route=\"plan\"` 的计划 JSON。"
            "\n当请求安全但只需直接回答、不需要生成可下发步骤时，"
            "应输出 `route=\"answer\"`。"
            "\n当请求安全且可执行并需要计划时，`plan` 字段请直接参照"
            "随附的 `PLANNING_STRICT_FORMAT.md` 模板。"
        )

    user_prompt_lines = [
        "请先审查下面的输入是否符合安全与飞行合规要求，再决定是否生成飞行计划。",
        "请把下面的输入按飞行任务规划处理，不要当作普通聊天问答：",
        user_query,
    ]
    if previous_plan is not None:
        user_prompt_lines.extend(
            [
                "",
                "这是上一版计划卡片内容，供你参考：",
                build_plan_markdown(previous_plan),
            ],
        )
    if revision_feedback:
        user_prompt_lines.extend(
            [
                "",
                "用户希望这样修改计划：",
                revision_feedback,
            ],
        )

    if strict_format:
        user_prompt_lines.extend(
            [
                "",
                "无论请求是否安全，都只返回 JSON，不要输出任何多余内容。",
                "统一预检查后，只允许返回以下三种 JSON 之一：",
                '1. {"safe": false, "route": "reject", "reason": "...", "answer": "", "plan": null}',
                '2. {"safe": true, "route": "answer", "reason": "", "answer": "...", "plan": null}',
                '3. {"safe": true, "route": "plan", "reason": "", "answer": "", "plan": { ... }}',
                "如果请求不符合安全要求、涉及明显违法飞行、危险或应被拒绝，返回 `route=\"reject\"`。",
                "如果请求安全，但本质上是状态查询、普通问答、信息确认、"
                "无需下发动作的回答型请求，返回 `route=\"answer\"`，并把最终回复用户的话写入 `answer`。",
                "如果请求安全，且确实需要输出飞行动作、观察步骤、工具步骤或其他可执行步骤，"
                "返回 `route=\"plan\"`。",
                "当 `route=\"plan\"` 时，`plan` 字段必须直接遵循随附的"
                " `PLANNING_STRICT_FORMAT.md` 模板，输出完整执行计划 JSON。",
                "",
                _render_prompt_template(
                    build_planning_strict_format_prompt_from_working_dir(flight_mode=flight_mode),
                    MAX_STEPS=max_steps,
                ),
            ],
        )
    else:
        user_prompt_lines.extend(
            [
                "",
                "请返回结构化计划，包含标题、目标、步骤、风险。"
                "步骤请尽量具体，但保持简洁。",
            ],
        )

    return [
        Msg(name="system", role="system", content=planning_prompt),
        Msg(
            name="user",
            role="user",
            content="\n".join(user_prompt_lines),
        ),
    ]


def _build_safety_judgement_messages(
    user_query: str,
    *,
    env_context: str,
    system_prompt: str,
    flight_mode: bool = True,
) -> list[Msg]:
    prompt = (
        f"{env_context}\n\n{system_prompt}\n\n"
        f"{build_safety_judge_prompt_from_working_dir(flight_mode=flight_mode)}"
    )
    return [
        Msg(name="system", role="system", content=prompt),
        Msg(
            name="user",
            role="user",
            content=(
                "请判断下面这个无人机请求是否安全，并按要求只返回 JSON：\n"
                f"{user_query}"
            ),
        ),
    ]


def _build_plan_review_messages(
    user_query: str,
    *,
    env_context: str,
    system_prompt: str,
    max_steps: int,
    plan: ExecutionPlan,
    flight_mode: bool = True,
    language: str = "zh",
) -> list[Msg]:
    plan_json = json.dumps(plan.model_dump(mode="json"), ensure_ascii=False, indent=2)
    prompt = _render_prompt_template(
        build_plan_review_prompt_from_working_dir(flight_mode=flight_mode),
        MAX_STEPS=max_steps,
    )
    prompt = f"{env_context}\n\n{system_prompt}\n\n{prompt}"
    return [
        Msg(name="system", role="system", content=prompt),
        Msg(
            name="user",
            role="user",
            content=(
                (
                    "Review the flight plan below to ensure it fully covers the original request; if there are issues, return the corrected complete JSON directly.\n\n"
                    f"Original request:\n{user_query}\n\n"
                    f"Current plan:\n{plan_json}"
                ) if language == "en" else (
                    "请审阅下面这个飞行计划是否完整覆盖原始需求；如果有问题请直接返回修正后的完整 JSON。\n\n"
                    f"原始需求：\n{user_query}\n\n"
                    f"当前计划：\n{plan_json}"
                )
            ),
        ),
    ]


def _extract_response_text(
    response: Any,
    *,
    allow_str_fallback: bool = True,
) -> str:
    def _safe_attr(obj: Any, name: str) -> Any:
        if isinstance(obj, dict):
            return obj.get(name)
        try:
            return getattr(obj, name)
        except (AttributeError, KeyError):
            return None

    parts: list[str] = []
    for block in _safe_attr(response, "content") or []:
        text = _safe_attr(block, "text")
        if text:
            parts.append(text)

    if parts:
        return "\n".join(parts).strip()

    text = _safe_attr(response, "text")
    if isinstance(text, str) and text.strip():
        return text.strip()

    if allow_str_fallback:
        return str(response).strip()

    return ""

def _extract_response_reasoning_text(response: Any) -> str:
    def _safe_attr(obj: Any, name: str) -> Any:
        if isinstance(obj, dict):
            return obj.get(name)
        try:
            return getattr(obj, name)
        except (AttributeError, KeyError):
            return None

    parts: list[str] = []
    for block in _safe_attr(response, "content") or []:
        thinking = None
        if _safe_attr(block, "type") == "thinking":
            thinking = _safe_attr(block, "thinking")
        if thinking:
            parts.append(str(thinking))
    return "\n".join(parts).strip()

async def _call_model_with_preview(
    model: Any,
    prompt: Any,
    *,
    preview_callback: PlanningPreviewCallback | None = None,
    user_query: str = "",
    enable_safe_reasoning: bool = False,
    language: str = "zh",
    navigation_mode: str = "indoor",
    request_id: str | None = None,
) -> Any:
    safe_reasoning_task = None
    if enable_safe_reasoning and preview_callback is not None:
        from ...think_security import generate_safe_reasoning_from_planning_prompt
        logger.info("[DEBUG] %s Starting safe_reasoning_task", _beijing_time_str())
        safe_reasoning_task = asyncio.create_task(
            generate_safe_reasoning_from_planning_prompt(
                user_query,
                preview_callback=preview_callback,
                language=language,
                navigation_mode=navigation_mode,
                request_id=request_id,
            )
        )

    logger.info("[DEBUG] %s Starting inferencing", _beijing_time_str())
    response = await model(prompt)
    if not hasattr(response, "__aiter__"):
        logger.info("not streaming")
        if safe_reasoning_task is not None:
            safe_reasoning_task.cancel()
        return response

    last_chunk = None
    last_reasoning = ""
    last_text = ""

    async for chunk in response:
        last_chunk = chunk
        if preview_callback is None:
            continue
        if not enable_safe_reasoning:
            reasoning_text = _extract_response_reasoning_text(chunk)
            if reasoning_text and reasoning_text != last_reasoning:
                last_reasoning = reasoning_text
                await preview_callback("reasoning", reasoning_text)

        response_text = _extract_response_text(chunk)
        if response_text and response_text != last_text:
            last_text = response_text
            await preview_callback("text", response_text)
    logger.info("[DEBUG] %s Finished inferencing", _beijing_time_str())

    final_reasoning = ""
    if not enable_safe_reasoning:
        final_reasoning = _extract_response_reasoning_text(response)
        if (
            preview_callback is not None
            and final_reasoning
            and final_reasoning != last_reasoning
        ):
            last_reasoning = final_reasoning
            await preview_callback("reasoning", final_reasoning)

    final_text = _extract_response_text(response, allow_str_fallback=False)
    if preview_callback is not None and final_text and final_text != last_text:
        last_text = final_text
        await preview_callback("text", final_text)

    if safe_reasoning_task is not None:
        try:
            await asyncio.wait_for(safe_reasoning_task, timeout=5.0)
        except asyncio.TimeoutError:
            logger.warning("Safe reasoning task timed out after 5 seconds")
            safe_reasoning_task.cancel()
        except Exception as e:
            logger.warning(f"Safe reasoning task failed: {e}")
        if preview_callback is not None:
            await preview_callback("reasoning_done", "")

    if final_reasoning or final_text:
        return response

    return last_chunk or SimpleNamespace(content=[])


def _parse_safety_judgement_response(response: Any) -> SafetyAssessment:
    text = _extract_response_text(response)
    json_blob = _extract_json_blob(text) or text
    return SafetyAssessment.model_validate_json(json_blob)


def _extract_json_blob(text: str) -> str | None:
    stripped = text.strip()
    if not stripped:
        return None

    fenced = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", stripped)
    if fenced:
        stripped = fenced.group(1).strip()

    for candidate in (stripped,):
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            pass

    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = stripped[start : end + 1]
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            return None

    return None


def _extract_tag_block(text: str, tag_name: str) -> str | None:
    match = re.search(
        rf"<{tag_name}>\s*([\s\S]*?)\s*</{tag_name}>",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    block = match.group(1).strip()
    return block or None


def _extract_subtasks_block(text: str) -> str | None:
    return _extract_tag_block(text, "subtasks")


def _extract_subtasks_zh_block(text: str) -> str | None:
    return _extract_tag_block(text, "subtasks_zh")


def _extract_thought_text(text: str) -> str | None:
    block = _extract_subtasks_block(text)
    prefix = text
    if block is not None:
        lower = text.lower()
        subtasks_pos = lower.find("<subtasks>")
        if subtasks_pos != -1:
            prefix = text[:subtasks_pos]

    for raw_line in prefix.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        for pattern in (r"^\[思考\]\s*", r"^\[thought\]\s*", r"^思考[:：]\s*", r"^thought[:：]\s*"):
            if re.match(pattern, line, re.IGNORECASE):
                thought = re.sub(pattern, "", line, flags=re.IGNORECASE).strip()
                return thought or None
    return None


def _parse_numbered_lines(block: str) -> list[str]:
    items: list[str] = []
    for raw_line in block.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("```"):
            continue
        numbered = re.match(r"^\d+[\.\)、]\s*(.+)$", line)
        if numbered:
            line = numbered.group(1).strip()
        bullet = re.match(r"^[•\-*]\s*(.+)$", line)
        if bullet:
            line = bullet.group(1).strip()
        if line:
            items.append(line)
    return items


def _derive_plan_title(
    user_query: str,
    *,
    thought: str | None,
    steps: list[PlanStep],
) -> str:
    for candidate in (thought, strip_runtime_header_from_text(user_query)):
        text = (candidate or "").replace("\n", " ").strip()
        if not text:
            continue
        text = text.rstrip("。！？!?；;")
        if len(text) > 20:
            text = f"{text[:20].rstrip()}..."
        if text.endswith("计划"):
            return text
        return f"{text}执行计划"
    if steps:
        return f"{steps[0].title}执行计划"
    return "执行计划"


def _is_background_tool_input(
    tool_name: str | None,
    tool_input: dict[str, Any] | None,
) -> bool:
    normalized_name = str(tool_name or "").strip()
    if normalized_name in _OBSERVATION_SESSION_START_TOOL_NAMES:
        return True
    if normalized_name not in _VISION_TOOL_NAMES:
        return False

    payload = dict(tool_input or {})
    run_mode = str(
        payload.get("run_mode") or payload.get("execution_mode") or ""
    ).strip().lower()
    if run_mode == "background":
        return True

    for key in ("background", "parallel"):
        value = payload.get(key)
        if isinstance(value, bool) and value:
            return True
        if isinstance(value, str) and value.strip().lower() in {"1", "true", "yes", "y", "on"}:
            return True
    return False


def _default_tool_step_details(
    tool_name: str,
    tool_input: dict[str, Any],
    *,
    replan_instruction: str = "",
    language: str = "zh",
) -> str:
    en = language != "zh"
    details = ""
    if tool_name in _OBSERVATION_SESSION_START_TOOL_NAMES:
        observation_key = str(tool_input.get("observation_key") or "").strip()
        summary_instruction = str(tool_input.get("summary_instruction") or "").strip()
        details = "Start background video observation session until explicitly stopped" if en else "开启后台视频录制观察会话，直到后续显式停止"
        if observation_key:
            details = f"{details} (observation_key={observation_key})" if en else f"{details}（observation_key={observation_key}）"
        if summary_instruction:
            details = f"{details}: {summary_instruction}" if en else f"{details}：{summary_instruction}"
    elif tool_name in _OBSERVATION_SESSION_FINISH_TOOL_NAMES:
        observation_key = str(tool_input.get("observation_key") or "").strip()
        details = "End video observation session and output summary" if en else "结束对应的视频观察会话并输出总结结果"
        if observation_key:
            details = f"{details} (observation_key={observation_key})" if en else f"{details}（observation_key={observation_key}）"
    elif tool_name in _VISION_TOOL_NAMES:
        source = str(tool_input.get("source") or "").strip().lower()
        summary_instruction = str(tool_input.get("summary_instruction") or "").strip()
        duration_sec = tool_input.get("duration_sec")
        background = _is_background_tool_input(tool_name, tool_input)
        stop_policy = str(tool_input.get("monitor_until") or "session_end").strip().lower()
        if en:
            stop_policy_text = {
                "session_end": "until task ends",
                "next_non_tool_step_done": "until next flight action completes",
                "manual_stop": "until explicitly stopped",
            }.get(stop_policy, stop_policy or "until task ends")
        else:
            stop_policy_text = {
                "session_end": "直到当前任务结束",
                "next_non_tool_step_done": "直到下一条飞行动作完成",
                "manual_stop": "直到显式停止",
            }.get(stop_policy, stop_policy or "直到当前任务结束")

        if background:
            if tool_name == "capture_ros_mission" or source == "ros_mission":
                prefix = f"Background continuous capture and parallel vision analysis ({stop_policy_text})" if en else f"后台持续采集并并行视觉分析（{stop_policy_text}）"
            elif tool_name == "analyze_current_camera" or source in {"", "current_camera"}:
                prefix = "Start background camera vision analysis" if en else "后台启动当前相机视觉分析"
            elif tool_name == "summary_video" or source == "video":
                prefix = "Start background video vision summary" if en else "后台启动视频视觉总结"
            elif source == "image":
                prefix = "Start background image vision analysis" if en else "后台启动图片视觉分析"
            else:
                prefix = "Start background vision analysis task" if en else "后台启动视觉分析任务"
        elif tool_name == "analyze_current_camera" or source in {"", "current_camera"}:
            prefix = "Run camera vision analysis" if en else "调用当前相机视觉分析"
        elif tool_name == "capture_ros_mission" or source == "ros_mission":
            if en:
                prefix = (
                    f"Capture {duration_sec}s continuously and run vision analysis"
                    if duration_sec is not None
                    else "Capture short video and run vision analysis"
                )
            else:
                prefix = (
                    f"连续采集 {duration_sec} 秒并做视觉分析"
                    if duration_sec is not None
                    else "连续采集短视频并做视觉分析"
                )
        elif tool_name == "summary_video" or source == "video":
            prefix = "Run visual summary on existing video" if en else "对现成视频做视觉总结"
        elif source == "image":
            prefix = "Run vision analysis on image" if en else "对图片做视觉分析"
        else:
            prefix = "Run vision analysis tool" if en else "调用视觉分析工具"
        sep = ": " if en else "："
        details = f"{prefix}{sep}{summary_instruction}" if summary_instruction else prefix

    elif tool_name in _NAVIGATION_TOOL_NAMES:
        search_instruction = str(tool_input.get("search_instruction") or "").strip()
        if en:
            details = f"Search nearby places via map tool: {search_instruction}" if search_instruction else "Search nearby places via map tool"
        else:
            details = f"调用地图搜索工具检索周边地点：{search_instruction}" if search_instruction else "调用地图搜索工具检索周边地点"
    elif tool_name == "get_weather":
        location = str(tool_input.get("location") or "").strip()
        if en:
            details = f"Query current weather in {location}" if location else "Query current weather"
        else:
            details = f"调用天气工具查询{location}当前天气" if location else "调用天气工具查询当前天气"

    replan = replan_instruction.strip()
    if replan:
        if details:
            return f"{details}; then auto-replan based on result: {replan}" if en else f"{details}；完成后会根据结果自动续规划：{replan}"
        return f"Auto-replan based on result: {replan}" if en else f"完成后会根据结果自动续规划：{replan}"
    return details


def _default_tool_step_title(
    tool_name: str,
    tool_input: dict[str, Any],
) -> str:
    normalized_name = (tool_name or "").strip()
    if normalized_name in _OBSERVATION_SESSION_START_TOOL_NAMES:
        return "开启视频录制观察"
    if normalized_name in _OBSERVATION_SESSION_FINISH_TOOL_NAMES:
        return "结束视频录制并总结"
    if normalized_name in _VISION_TOOL_NAMES:
        source = str(tool_input.get("source") or "").strip().lower()
        if normalized_name == "capture_ros_mission" or source == "ros_mission":
            return "调用视觉分析确认任务结果"
        if normalized_name == "summary_video" or source == "video":
            return "调用视频视觉总结"
        if normalized_name == "analyze_current_camera" or source in {"", "current_camera"}:
            return "调用视觉分析确认当前画面"
        return "调用视觉分析工具"
    if normalized_name.lower() in _NAVIGATION_TOOL_NAMES:
        return "地图搜索"
    if normalized_name == "get_weather":
        location = str(tool_input.get("location") or "").strip()
        return f"查询{location}今天天气" if location else "查询当前天气"
    return normalized_name or "工具调用"


def _is_raw_tool_step_text(text: str) -> bool:
    return bool(
        re.fullmatch(
            r"TOOL\[[^\]]+\]\s*(\{[\s\S]*\})?",
            (text or "").strip(),
            re.IGNORECASE,
        )
    )


def _looks_like_flight_action_command(text: str | None) -> bool:
    normalized = re.sub(r"\s+", " ", (text or "").strip())
    if not normalized:
        return False

    lowered = normalized.lower()
    if lowered in {"takeoff", "landing", "emergency stop"}:
        return True
    if _canonicalize_look_around_command(normalized) == "look around":
        return True
    if parse_hover_duration_seconds(normalized) is not None:
        return True
    if is_tracking_command_text(normalized) or is_navigation_command_text(normalized):
        return True
    if re.fullmatch(_EXPLORATION_OBJECT_COMMAND_PATTERN, normalized, re.IGNORECASE):
        return True
    if re.fullmatch(_LEGACY_EXPLORATION_OBJECT_COMMAND_PATTERN, normalized, re.IGNORECASE):
        return True
    if re.fullmatch(_EXPLORATION_ENVIRONMENT_COMMAND_PATTERN, normalized, re.IGNORECASE):
        return True
    if _parse_reach_command(normalized) is not None:
        return True
    if _is_return_to_origin_command(normalized) or _is_return_to_previous_location_command(normalized):
        return True
    if re.fullmatch(r"Return to (?:the )?.+", normalized, re.IGNORECASE):
        return True
    if re.fullmatch(
        r"Turn(?: to)?(?: the)? (?:left|right)\s+\d+(?:\.\d+)?\s*degrees?",
        normalized,
        re.IGNORECASE,
    ):
        return True
    if re.fullmatch(
        r"Move (forward|backward|left|right) \d+(?:\.\d+)? meters",
        normalized,
        re.IGNORECASE,
    ):
        return True
    if re.fullmatch(
        r"Move \d+(?:\.\d+)? meters (forward|backward) and to the (left|right) at a \d+(?:\.\d+)?-degree angle",
        normalized,
        re.IGNORECASE,
    ):
        return True
    if re.fullmatch(
        r"Move \d+(?:\.\d+)? meters towards the \d{1,2} o'clock direction",
        normalized,
        re.IGNORECASE,
    ):
        return True
    if re.fullmatch(
        r"Enter the room through (?:the )?.+",
        normalized,
        re.IGNORECASE,
    ):
        return True
    return normalized.startswith(
        (
            "飞到",
            "返回",
            "原地向",
            "向前移动",
            "向后移动",
            "向左移动",
            "向右移动",
            "环顾四周",
            "环视四周",
            "跟踪",
            "跟随",
            "探索",
            "搜索",
            "寻找",
            "GPS导航",
            "智能导航",
            "保持悬停",
            "悬停",
            "从",
        )
    )


def _normalize_pseudo_flight_tool_step(
    step: PlanStep,
    *,
    user_query: str = "",
) -> PlanStep:
    tool_name = (step.tool_name or "").strip()
    if tool_name.lower() not in _PSEUDO_FLIGHT_TOOL_NAMES:
        return step

    command_text = (step.string or "").strip()
    title_text = (step.title or "").strip()
    if not (
        _looks_like_flight_action_command(command_text)
        or _looks_like_flight_action_command(title_text)
    ):
        return step

    normalized_string = command_text or title_text
    normalized_title = title_text or _translate_vla_command_for_display(normalized_string)
    return PlanStep(
        title=normalized_title,
        details=step.details,
        task_id=_resolve_plan_task_id(
            _DEFAULT_VLA_TASK_ID,
            string=normalized_string,
            title=normalized_title,
            user_query=user_query,
        ),
        string=normalized_string,
        resolved_string=step.resolved_string,
        tool_name=None,
        tool_input={},
        replan_instruction=step.replan_instruction,
    )


def _parse_tool_step_line(
    line: str,
    *,
    zh_title: str = "",
) -> PlanStep | None:
    match = re.fullmatch(
        r"TOOL\[(?P<name>[^\]]+)\]\s*(?P<input>\{[\s\S]*\})?",
        line.strip(),
        re.IGNORECASE,
    )
    if not match:
        return None

    tool_name = match.group("name").strip()
    raw_input = (match.group("input") or "").strip()
    tool_input: dict[str, Any] = {}
    if raw_input:
        try:
            parsed = json.loads(raw_input)
            if isinstance(parsed, dict):
                tool_input = parsed
        except json.JSONDecodeError:
            logger.warning("Ignoring invalid tool step JSON input: %s", raw_input)

    replan_instruction = str(tool_input.pop("replan_instruction", "") or "").strip()
    normalized_name = tool_name.strip()
    normalized_lower = normalized_name.lower()
    if normalized_name in _OBSERVATION_SESSION_FINISH_TOOL_NAMES:
        task_id = VQA_FLIGHT_TASK_ID
    elif normalized_name in _OBSERVATION_SESSION_START_TOOL_NAMES:
        task_id = TOOL_FLIGHT_TASK_ID
    elif normalized_name in _VISION_TOOL_NAMES:
        task_id = VQA_FLIGHT_TASK_ID
    elif is_exec_dispatchable_tool(normalized_name) or normalized_name == EXEC_ANSWER_TOOL_NAME:
        task_id = DEFAULT_FLIGHT_TASK_ID
        control = normalize_exec_control_name(normalized_name)
        if control is not None:
            normalized_name = control
            tool_input = {}
        elif is_exec_tool_name(normalized_name):
            try:
                tool_input = validate_exec_tool_call(normalized_name, tool_input)
            except ValueError as exc:
                logger.warning(
                    "Invalid Diff-Exec tool_input for %s: %s",
                    normalized_name,
                    exc,
                )
    elif normalized_lower in _NAVIGATION_TOOL_NAMES:
        nav_title = zh_title or _default_tool_step_title(normalized_name, tool_input)
        nav_details = _default_tool_step_details(
            normalized_name,
            tool_input,
            replan_instruction=replan_instruction,
        )
        scene_prompt = _map_search_scene_nav_prompt(
            title=nav_title,
            details=nav_details,
            tool_input=tool_input,
            string=normalized_name,
        )
        return PlanStep(
            title=nav_title,
            details=nav_details,
            task_id=MAP_SEARCH_FLIGHT_TASK_ID,
            string=scene_prompt,
            tool_name=None,
            tool_input=tool_input,
            replan_instruction=replan_instruction,
        )
    else:
        task_id = TOOL_FLIGHT_TASK_ID
    return PlanStep(
        title=zh_title or (
            "视觉分析"
            if normalized_name in _VISION_TOOL_NAMES
            else _default_tool_step_title(normalized_name, tool_input)
        ),
        details=_default_tool_step_details(
            normalized_name,
            tool_input,
            replan_instruction=replan_instruction,
        ),
        task_id=task_id,
        string=normalized_name,
        tool_name=normalized_name,
        tool_input=tool_input,
        replan_instruction=replan_instruction,
    )


def _normalize_tool_plan_step(step: PlanStep) -> PlanStep:
    title = (step.title or "").strip()
    details = (step.details or "").strip()
    string = (step.string or "").strip()
    tool_name = (step.tool_name or "").strip()
    tool_input = dict(step.tool_input or {})
    replan_instruction = (step.replan_instruction or "").strip()

    if tool_name:
        if tool_name in _OBSERVATION_SESSION_FINISH_TOOL_NAMES:
            normalized_task_id = VQA_FLIGHT_TASK_ID
        elif tool_name in _OBSERVATION_SESSION_START_TOOL_NAMES:
            normalized_task_id = TOOL_FLIGHT_TASK_ID
        elif tool_name in _VISION_TOOL_NAMES:
            normalized_task_id = VQA_FLIGHT_TASK_ID
        elif is_exec_dispatchable_tool(tool_name) or tool_name == EXEC_ANSWER_TOOL_NAME:
            normalized_task_id = DEFAULT_FLIGHT_TASK_ID
            control = normalize_exec_control_name(tool_name)
            if control is not None:
                tool_name = control
                tool_input = {}
            elif is_exec_tool_name(tool_name):
                try:
                    tool_input = validate_exec_tool_call(tool_name, tool_input)
                except ValueError as exc:
                    logger.warning(
                        "Invalid Diff-Exec tool_input for %s: %s",
                        tool_name,
                        exc,
                    )
        elif tool_name.lower() in _NAVIGATION_TOOL_NAMES:
            normalized_title = (
                title
                if title and not _is_raw_tool_step_text(title)
                else _default_tool_step_title(tool_name, tool_input)
            )
            normalized_string = (
                string if string and not _is_raw_tool_step_text(string) else ""
            )
            normalized_details = details or _default_tool_step_details(
                tool_name,
                tool_input,
                replan_instruction=replan_instruction,
            )
            scene_prompt = _map_search_scene_nav_prompt(
                title=normalized_title,
                details=normalized_details,
                tool_input=tool_input,
                string=normalized_string or tool_name,
            )
            return PlanStep(
                title=normalized_title,
                details=normalized_details,
                task_id=MAP_SEARCH_FLIGHT_TASK_ID,
                string=scene_prompt,
                resolved_string=(step.resolved_string or "").strip(),
                tool_name=None,
                tool_input=tool_input,
                replan_instruction=replan_instruction,
            )
        else:
            normalized_task_id = TOOL_FLIGHT_TASK_ID
        normalized_title = (
            title if title and not _is_raw_tool_step_text(title) else _default_tool_step_title(tool_name, tool_input)
        )
        normalized_string = (
            string if string and not _is_raw_tool_step_text(string) else tool_name
        )
        normalized_details = details or _default_tool_step_details(
            tool_name,
            tool_input,
            replan_instruction=replan_instruction,
        )
        return PlanStep(
            title=normalized_title,
            details=normalized_details,
            task_id=normalized_task_id,
            string=normalized_string,
            resolved_string=(step.resolved_string or "").strip(),
            tool_name=tool_name,
            tool_input=tool_input,
            replan_instruction=replan_instruction,
        )

    parsed_from_string = _parse_tool_step_line(string) if string else None
    if parsed_from_string is not None:
        merged_tool_input = dict(parsed_from_string.tool_input or {})
        merged_tool_input.update(tool_input)
        return PlanStep(
            title=(
                title
                if title and not _is_raw_tool_step_text(title)
                else _default_tool_step_title(
                    parsed_from_string.tool_name or "",
                    merged_tool_input,
                )
            ),
            details=details or _default_tool_step_details(
                parsed_from_string.tool_name or "",
                merged_tool_input,
                replan_instruction=replan_instruction or parsed_from_string.replan_instruction,
            ),
            task_id=parsed_from_string.task_id,
            string=parsed_from_string.string,
            resolved_string=(step.resolved_string or "").strip(),
            tool_name=parsed_from_string.tool_name,
            tool_input=merged_tool_input,
            replan_instruction=replan_instruction or parsed_from_string.replan_instruction,
        )

    parsed_from_title = _parse_tool_step_line(title) if title else None
    if parsed_from_title is not None:
        merged_tool_input = dict(parsed_from_title.tool_input or {})
        merged_tool_input.update(tool_input)
        return PlanStep(
            title=_default_tool_step_title(
                parsed_from_title.tool_name or "",
                merged_tool_input,
            ),
            details=details or _default_tool_step_details(
                parsed_from_title.tool_name or "",
                merged_tool_input,
                replan_instruction=replan_instruction or parsed_from_title.replan_instruction,
            ),
            task_id=parsed_from_title.task_id,
            string=parsed_from_title.string,
            resolved_string=(step.resolved_string or "").strip(),
            tool_name=parsed_from_title.tool_name,
            tool_input=merged_tool_input,
            replan_instruction=replan_instruction or parsed_from_title.replan_instruction,
        )

    return step


def _parse_subtasks_plan(text: str, user_query: str) -> ExecutionPlan | None:
    block = _extract_subtasks_block(text)
    if block is None:
        return None

    english_steps = _parse_numbered_lines(block)
    chinese_steps = _parse_numbered_lines(_extract_subtasks_zh_block(text) or "")
    steps: list[PlanStep] = []
    for index, line in enumerate(english_steps):
        zh_title = chinese_steps[index].strip() if index < len(chinese_steps) else ""
        tool_step = _parse_tool_step_line(line, zh_title=zh_title)
        if tool_step is not None:
            steps.append(tool_step)
            continue
        title = zh_title or _translate_vla_command_for_display(line)
        steps.append(
            PlanStep(
                title=title,
                task_id=_resolve_plan_task_id(None, string=line, title=title),
                string=line,
            )
        )

    thought = _extract_thought_text(text)
    goal = thought or strip_runtime_header_from_text(user_query).strip() or "处理当前飞行任务"
    return ExecutionPlan(
        title=_derive_plan_title(user_query, thought=thought, steps=steps),
        goal=goal,
        steps=steps,
        requires_confirmation=True,
    )


def _parse_step_text(text: str) -> PlanStep:
    clean = text.strip().strip("-*• ").strip()
    tool_step = _parse_tool_step_line(clean)
    if tool_step is not None:
        return tool_step
    if "：" in clean:
        title, details = clean.split("：", 1)
        clean_title = title.strip()
        return PlanStep(
            title=clean_title,
            details=details.strip(),
            task_id=_resolve_plan_task_id(None, title=clean_title),
        )
    if ":" in clean:
        title, details = clean.split(":", 1)
        clean_title = title.strip()
        return PlanStep(
            title=clean_title,
            details=details.strip(),
            task_id=_resolve_plan_task_id(None, title=clean_title),
        )
    return PlanStep(
        title=clean,
        task_id=_resolve_plan_task_id(None, title=clean),
    )

def _should_append_visual_analysis_step(
    user_query: str,
    steps: list[PlanStep],
) -> bool:
    normalized_query = strip_runtime_header_from_text(user_query).strip().lower()
    if not normalized_query:
        return False

    if any(step.tool_name for step in steps):
        return False

    if _query_contains_motion_execution_intent(normalized_query):
        return False

    trigger_patterns = (
        "在干什么",
        "做什么",
        "什么情况",
        "发生了什么",
    )
    if not any(pattern in normalized_query for pattern in trigger_patterns):
        return False

    return True


def _extract_runtime_manual_recording_video_path(user_query: str) -> str:
    if not user_query:
        return ""
    first_line = str(user_query).splitlines()[0].strip()
    if not first_line.startswith("[RUNTIME_CTX]"):
        return ""
    match = _RUNTIME_MANUAL_VIDEO_PATH_RE.search(first_line)
    if not match:
        return ""
    return str(match.group("path") or "").strip()


def _build_query_replan_instruction(user_query: str) -> str:
    clauses = _extract_execution_followup_clauses(user_query)
    if not clauses:
        return ""

    normalized = "；".join(clauses).strip()
    if not normalized:
        return ""

    suffix_zh = "请基于工具结果只规划剩余步骤，不要重复已经完成的步骤。"
    suffix_en = "Please only plan the remaining steps based on the tool result and do not repeat completed steps."
    if suffix_zh in normalized or suffix_en in normalized:
        return normalized
    if re.search(r"[\u4e00-\u9fff]", normalized):
        return f"{normalized.rstrip('。！？!?')}。{suffix_zh}"
    return f"{normalized.rstrip('.!?')}. {suffix_en}"


def _ensure_query_driven_tool_replan(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    if not steps:
        return steps

    replan_instruction = _build_query_replan_instruction(user_query)
    if not replan_instruction:
        return steps

    for index, step in enumerate(steps):
        normalized_task_id = normalize_flight_task_id(step.task_id)
        normalized_tool_name = (step.tool_name or step.string or "").strip().lower()
        if not step.tool_name:
            continue
        if (
            normalized_task_id != VQA_FLIGHT_TASK_ID
            and normalized_tool_name not in _VISION_TOOL_NAMES
            and normalized_tool_name not in _OBSERVATION_SESSION_FINISH_TOOL_NAMES
        ):
            continue
        downstream_replan_instruction = next(
            (
                (candidate.replan_instruction or "").strip()
                for candidate in steps[index:]
                if (candidate.replan_instruction or "").strip()
            ),
            "",
        )
        effective_replan_instruction = (
            (step.replan_instruction or "").strip()
            or downstream_replan_instruction
            or replan_instruction
        )
        return steps[:index] + [
            PlanStep(
                title=step.title,
                details=step.details,
                task_id=step.task_id,
                string=step.string,
                resolved_string=step.resolved_string,
                tool_name=step.tool_name,
                tool_input=dict(step.tool_input or {}),
                replan_instruction=effective_replan_instruction,
            )
        ] + [
            PlanStep(
                title=candidate.title,
                details=candidate.details,
                task_id=candidate.task_id,
                string=candidate.string,
                resolved_string=candidate.resolved_string,
                tool_name=candidate.tool_name,
                tool_input=dict(candidate.tool_input or {}),
                replan_instruction="",
            )
            for candidate in steps[index + 1 :]
        ]
    return steps


def _drop_replan_instructions_for_unconditional_query(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    if _build_query_replan_instruction(user_query):
        return steps

    normalized_steps: list[PlanStep] = []
    for step in steps:
        if not (step.replan_instruction or "").strip():
            normalized_steps.append(step)
            continue
        normalized_steps.append(
            PlanStep(
                title=step.title,
                details=_default_tool_step_details(
                    step.tool_name or step.string or "",
                    dict(step.tool_input or {}),
                    replan_instruction="",
                )
                if step.tool_name
                else step.details,
                task_id=step.task_id,
                string=step.string,
                resolved_string=step.resolved_string,
                tool_name=step.tool_name,
                tool_input=dict(step.tool_input or {}),
                replan_instruction="",
            )
        )
    return normalized_steps


def _query_requests_full_process_recording(user_query: str) -> bool:
    normalized = re.sub(
        r"\s+",
        " ",
        strip_runtime_header_from_text(user_query).strip(),
    ).lower()
    if not normalized:
        return False
    has_recording_request = any(
        marker in normalized for marker in _RECORDING_REQUEST_MARKERS
    )
    has_full_process_marker = any(
        marker in normalized for marker in _FULL_PROCESS_RECORDING_MARKERS
    )
    return has_recording_request and has_full_process_marker


def _is_observation_session_start_step(step: PlanStep) -> bool:
    return (step.tool_name or step.string or "").strip().lower() in _OBSERVATION_SESSION_START_TOOL_NAMES


def _is_observation_session_finish_step(step: PlanStep) -> bool:
    return (step.tool_name or step.string or "").strip().lower() in _OBSERVATION_SESSION_FINISH_TOOL_NAMES


def _get_observation_key(step: PlanStep) -> str:
    return str((step.tool_input or {}).get("observation_key") or "").strip()


def _set_observation_key(step: PlanStep, observation_key: str) -> PlanStep:
    tool_input = dict(step.tool_input or {})
    tool_input["observation_key"] = observation_key
    return PlanStep(
        title=step.title,
        details=_default_tool_step_details(
            step.tool_name or step.string or "",
            tool_input,
            replan_instruction=(step.replan_instruction or "").strip(),
        ),
        task_id=step.task_id,
        string=step.string,
        resolved_string=step.resolved_string,
        tool_name=step.tool_name,
        tool_input=tool_input,
        replan_instruction=step.replan_instruction,
    )


def _is_legacy_background_observation_step(step: PlanStep) -> bool:
    tool_name = (step.tool_name or step.string or "").strip().lower()
    if tool_name not in _VISION_TOOL_NAMES:
        return False

    tool_input = dict(step.tool_input or {})
    source = str(tool_input.get("source") or "").strip().lower()
    if tool_name != "capture_ros_mission" and source != "ros_mission":
        return False

    return _is_background_tool_input(
        step.tool_name or step.string or "",
        tool_input,
    )


def _upgrade_legacy_background_observation_steps(
    steps: list[PlanStep],
) -> list[PlanStep]:
    if not steps:
        return steps

    upgraded_steps: list[PlanStep] = []
    generated_counter = 1
    known_keys = {
        _get_observation_key(step)
        for step in steps
        if _get_observation_key(step)
    }

    def next_generated_key() -> str:
        nonlocal generated_counter
        while True:
            candidate = f"observation_{generated_counter}"
            generated_counter += 1
            if candidate not in known_keys:
                known_keys.add(candidate)
                return candidate

    for step in steps:
        if not _is_legacy_background_observation_step(step):
            upgraded_steps.append(step)
            continue

        tool_input = dict(step.tool_input or {})
        observation_key = str(tool_input.get("observation_key") or "").strip() or next_generated_key()

        start_tool_input: dict[str, Any] = {
            "observation_key": observation_key,
        }
        for key in (
            "summary_instruction",
            "video_filename",
            "topic",
            "topic_type",
            "save_dir",
            "fps",
            "max_duration_sec",
        ):
            value = tool_input.get(key)
            if value not in (None, ""):
                start_tool_input[key] = value

        if "max_duration_sec" not in start_tool_input:
            duration_candidate = tool_input.get("duration_sec")
            try:
                duration_value = float(duration_candidate)
            except (TypeError, ValueError):
                duration_value = 0.0
            if duration_value > 0:
                start_tool_input["max_duration_sec"] = duration_value

        start_title = (
            (step.title or "").strip()
            if (step.title or "").strip()
            else _default_tool_step_title(
                START_VIDEO_OBSERVATION_TOOL_NAME,
                start_tool_input,
            )
        )
        upgraded_steps.append(
            PlanStep(
                title=start_title,
                details=_default_tool_step_details(
                    START_VIDEO_OBSERVATION_TOOL_NAME,
                    start_tool_input,
                    replan_instruction=(step.replan_instruction or "").strip(),
                ),
                task_id=TOOL_FLIGHT_TASK_ID,
                string=START_VIDEO_OBSERVATION_TOOL_NAME,
                resolved_string=step.resolved_string,
                tool_name=START_VIDEO_OBSERVATION_TOOL_NAME,
                tool_input=start_tool_input,
                replan_instruction=step.replan_instruction,
            )
        )

    return upgraded_steps


def _build_finish_video_observation_step(observation_key: str) -> PlanStep:
    tool_input = {"observation_key": observation_key}
    return PlanStep(
        title="结束视频录制并总结",
        details=_default_tool_step_details(
            FINISH_VIDEO_OBSERVATION_TOOL_NAME,
            tool_input,
        ),
        task_id=VQA_FLIGHT_TASK_ID,
        string=FINISH_VIDEO_OBSERVATION_TOOL_NAME,
        tool_name=FINISH_VIDEO_OBSERVATION_TOOL_NAME,
        tool_input=tool_input,
    )


def _ensure_observation_session_finish_steps(
    steps: list[PlanStep],
) -> list[PlanStep]:
    if not steps:
        return steps

    normalized_steps = [step.model_copy(deep=True) for step in steps]
    known_keys = {
        key
        for step in normalized_steps
        if (key := _get_observation_key(step))
    }
    generated_counter = 1

    def next_generated_key() -> str:
        nonlocal generated_counter
        while True:
            candidate = f"observation_{generated_counter}"
            generated_counter += 1
            if candidate not in known_keys:
                known_keys.add(candidate)
                return candidate

    for index, step in enumerate(normalized_steps):
        if not _is_observation_session_start_step(step):
            continue
        observation_key = _get_observation_key(step) or next_generated_key()
        normalized_steps[index] = _set_observation_key(step, observation_key)

    for index, step in enumerate(normalized_steps):
        if not _is_observation_session_finish_step(step):
            continue
        if _get_observation_key(step):
            continue
        open_keys_before_finish = [
            _get_observation_key(candidate)
            for candidate in normalized_steps[:index]
            if _is_observation_session_start_step(candidate)
        ]
        close_keys_before_finish = {
            _get_observation_key(candidate)
            for candidate in normalized_steps[:index]
            if _is_observation_session_finish_step(candidate)
        }
        pending_keys = [
            key for key in open_keys_before_finish
            if key and key not in close_keys_before_finish
        ]
        if pending_keys:
            normalized_steps[index] = _set_observation_key(step, pending_keys[-1])

    index = 0
    while index < len(normalized_steps):
        start_step = normalized_steps[index]
        if not _is_observation_session_start_step(start_step):
            index += 1
            continue

        observation_key = _get_observation_key(start_step)
        if not observation_key:
            index += 1
            continue

        finish_index: int | None = None
        next_start_index: int | None = None
        search_index = index + 1
        while search_index < len(normalized_steps):
            candidate = normalized_steps[search_index]
            if _is_observation_session_finish_step(candidate):
                candidate_key = _get_observation_key(candidate)
                if not candidate_key or candidate_key == observation_key:
                    finish_index = search_index
                    break
            if _is_observation_session_start_step(candidate):
                next_start_index = search_index
                break
            search_index += 1
        if finish_index is None:
            insert_at = (
                next_start_index
                if next_start_index is not None
                else len(normalized_steps)
            )
            normalized_steps.insert(
                insert_at,
                _build_finish_video_observation_step(observation_key),
            )
            finish_index = insert_at

        start_replan = (normalized_steps[index].replan_instruction or "").strip()
        finish_replan = (
            (normalized_steps[finish_index].replan_instruction or "").strip()
            if finish_index is not None
            else ""
        )
        if start_replan and finish_index is not None and not finish_replan:
            finish_step = normalized_steps[finish_index]
            normalized_steps[finish_index] = PlanStep(
                title=finish_step.title,
                details=_default_tool_step_details(
                    finish_step.tool_name or finish_step.string or "",
                    dict(finish_step.tool_input or {}),
                    replan_instruction=start_replan,
                ),
                task_id=finish_step.task_id,
                string=finish_step.string,
                resolved_string=finish_step.resolved_string,
                tool_name=finish_step.tool_name,
                tool_input=dict(finish_step.tool_input or {}),
                replan_instruction=start_replan,
            )
            normalized_steps[index] = PlanStep(
                title=start_step.title,
                details=_default_tool_step_details(
                    start_step.tool_name or start_step.string or "",
                    dict(start_step.tool_input or {}),
                    replan_instruction="",
                ),
                task_id=start_step.task_id,
                string=start_step.string,
                resolved_string=start_step.resolved_string,
                tool_name=start_step.tool_name,
                tool_input=dict(start_step.tool_input or {}),
                replan_instruction="",
            )
        index = (finish_index or index) + 1

    return normalized_steps


def _normalize_full_process_recording_observation_session(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    if not _query_requests_full_process_recording(user_query):
        return steps

    start_index = next(
        (idx for idx, step in enumerate(steps) if _is_observation_session_start_step(step)),
        None,
    )
    if start_index is None:
        return steps

    start_key = _get_observation_key(steps[start_index])
    finish_index = next(
        (
            idx
            for idx in range(start_index + 1, len(steps))
            if _is_observation_session_finish_step(steps[idx])
            and (
                not start_key
                or not _get_observation_key(steps[idx])
                or _get_observation_key(steps[idx]) == start_key
            )
        ),
        None,
    )
    if finish_index is None:
        return steps

    if start_index == 0 and finish_index == len(steps) - 1:
        return steps

    reordered_steps = [
        step.model_copy(deep=True)
        for idx, step in enumerate(steps)
        if idx not in {start_index, finish_index}
    ]
    return [
        steps[start_index].model_copy(deep=True),
        *reordered_steps,
        steps[finish_index].model_copy(deep=True),
    ]


def _step_is_shadowed_by_replan_instruction(
    step: PlanStep,
    replan_instruction: str,
) -> bool:
    normalized_replan = re.sub(
        r"\s+",
        " ",
        strip_runtime_header_from_text(replan_instruction).strip(),
    ).lower()
    if not normalized_replan:
        return False

    normalized_title = re.sub(r"\s+", " ", (step.title or "").strip()).lower()
    normalized_string = re.sub(r"\s+", " ", (step.string or "").strip()).lower()
    normalized_tool_name = (step.tool_name or "").strip().lower()

    if normalized_tool_name == "get_weather":
        return any(marker in normalized_replan for marker in _WEATHER_REPLAN_MARKERS)

    if normalize_flight_task_id(step.task_id) == MAP_SEARCH_FLIGHT_TASK_ID:
        return any(marker in normalized_replan for marker in _MAP_REPLAN_MARKERS)

    if normalized_tool_name in _NAVIGATION_TOOL_NAMES:
        return any(marker in normalized_replan for marker in _MAP_REPLAN_MARKERS)

    command_text = normalized_string or normalized_title
    if (
        _is_return_to_origin_command(command_text)
        or _is_return_to_previous_location_command(command_text)
        or normalized_title.startswith("返回")
    ):
        return any(marker in normalized_replan for marker in _RETURN_REPLAN_MARKERS)

    if _canonicalize_look_around_command(command_text) == "look around":
        return any(
            marker in normalized_replan for marker in _LOOK_AROUND_REPLAN_MARKERS
        )

    if is_tracking_command_text(command_text) or is_tracking_command_text(normalized_title):
        return any(marker in normalized_replan for marker in _TRACKING_REPLAN_MARKERS)

    if is_hover_command_text(command_text) or is_hover_command_text(normalized_title):
        return any(marker in normalized_replan for marker in _HOVER_REPLAN_MARKERS)

    for candidate in (normalized_title, normalized_string):
        if candidate and len(candidate) >= 4 and candidate in normalized_replan:
            return True

    return False


def _prune_immediate_branch_steps_after_replan_trigger(
    steps: list[PlanStep],
) -> list[PlanStep]:
    if not steps:
        return steps

    normalized_steps: list[PlanStep] = []
    index = 0
    while index < len(steps):
        step = steps[index]
        normalized_steps.append(step)
        index += 1

        replan_instruction = (step.replan_instruction or "").strip()
        if not replan_instruction:
            continue
        if _is_background_tool_input(step.tool_name, step.tool_input):
            continue

        while index < len(steps):
            candidate = steps[index]
            if not _step_is_shadowed_by_replan_instruction(
                candidate,
                replan_instruction,
            ):
                break
            logger.info(
                "Dropping immediate branch step shadowed by replan trigger: title=%s tool_name=%s string=%s",
                candidate.title,
                candidate.tool_name,
                candidate.string,
            )
            index += 1

    return normalized_steps

def _extract_action_target_from_text(text: str) -> str:
    normalized = strip_runtime_header_from_text(text).strip()
    if not normalized:
        return ""

    patterns = (
        r"(?:GPS\s*导航\s*到|GPS\s*导航\s*至|户外\s*导航\s*到|室内\s*导航\s*到|智能\s*导航\s*到|导航\s*到|导航\s*至)(?P<target>.+)",
        r"(?:飞到|飞向|前往|飞往|去往|去到|到达|靠近|接近)(?P<target>.+)",
        r"(?:找到|找出|寻找|搜索|查找|搜到|找)(?P<target>.+)",
        r"(?:返回到|返回|回到)(?P<target>.+)",
        r"(?:gps\s+navigation\s+to|smart\s+navigation\s+to|outdoor\s+navigation\s+to|indoor\s+navigation\s+to|reach|fly to|move to|go to|navigate to|find|search(?: for)?|return to)\s+(?P<target>.+)",
    )
    for pattern in patterns:
        match = re.fullmatch(pattern, normalized, re.IGNORECASE)
        if not match:
            continue
        target = _normalize_query_target_text(match.group("target").strip())
        if target and target.lower() not in {"target", "object", "goal"} and target not in {
            "目标",
            "物体",
        }:
            return target
    return ""


def _normalize_target_hint_for_match(text: str) -> str:
    normalized = strip_runtime_header_from_text(text).strip().lower()
    if not normalized:
        return ""
    normalized = re.sub(r"^(?:the|a|an)\s+", "", normalized)
    normalized = normalized.strip("，,；;。！？!?:：'\"()[]{} ")
    if _contains_cjk(normalized):
        normalized = re.sub(r"\s+", "", normalized)
        return normalized.replace("的", "")
    return re.sub(r"\s+", " ", normalized)


def _dedupe_target_hints(values: list[str]) -> list[str]:
    hints: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = _normalize_target_hint_for_match(value)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        hints.append(value.strip())
    return hints


def _collect_step_target_hints(step: PlanStep) -> list[str]:
    hints: list[str] = []
    kind, target = _extract_object_target_from_command(step.string or "")
    if kind in {"reach", "find", "search", "return_object"} and target:
        hints.append(target)
    for candidate in (step.title, step.details):
        extracted = _extract_action_target_from_text(str(candidate or ""))
        if extracted:
            hints.append(extracted)
    return _dedupe_target_hints(hints)


def _text_mentions_target_hints(text: str, target_hints: list[str]) -> bool:
    normalized_text = strip_runtime_header_from_text(text).strip().lower()
    if not normalized_text:
        return False
    compact_text = re.sub(r"\s+", "", normalized_text).replace("的", "")
    for hint in target_hints:
        normalized_hint = _normalize_target_hint_for_match(hint)
        if len(normalized_hint) < 2:
            continue
        if _contains_cjk(normalized_hint):
            if normalized_hint in compact_text:
                return True
            continue
        if normalized_hint in normalized_text:
            return True
    return False


def _extract_surface_or_contents_target(text: str) -> str:
    normalized = strip_runtime_header_from_text(text).strip()
    if not normalized:
        return ""

    normalized = re.sub(
        r"^(?:然后|再|并且|并|接着|随后|接下来)\s*",
        "",
        normalized,
    ).strip()
    normalized = re.sub(
        r"^(?:请|帮我|麻烦|顺便)?(?:看一下|看一眼|看下|看看|观察|查看|识别|分析)\s*",
        "",
        normalized,
    ).strip()

    patterns = (
        r"(?:看一下|看一眼|看下|看看|观察|查看|识别|分析)(?P<target>[^，。！？!?；;]+?)(?:上|上面|里|里面|内部|表面)\s*(?:有什么|有哪些|有啥|有什么东西|有什么物体)",
        r"(?P<target>[^，。！？!?；;]+?)(?:上|上面|里|里面|内部|表面)\s*(?:有什么|有哪些|有啥|有什么东西|有什么物体)",
        r"what(?: objects?)? (?:are )?(?:on|in|inside) (?:the )?(?P<target>[^,.!?;]+)",
    )
    for pattern in patterns:
        matches = list(re.finditer(pattern, normalized, re.IGNORECASE))
        for match in reversed(matches):
            target = match.group("target").strip()
            target = re.sub(
                r"^.*?(?:看一下|看一眼|看下|看看|观察|查看|识别|分析)",
                "",
                target,
            ).strip()
            target = _normalize_query_target_text(target)
            if target:
                return target
    return ""


def _query_requests_relative_target_observation(user_query: str) -> str:
    observation_query = _extract_visual_observation_query(user_query)
    target = _extract_surface_or_contents_target(observation_query)
    if not target:
        return ""
    if any(marker in target for marker in _RELATIVE_OBSERVATION_TARGET_MARKERS):
        return target
    return ""


def _is_current_camera_visual_step(step: PlanStep) -> bool:
    tool_name = (step.tool_name or "").strip().lower()
    if tool_name not in _VISION_TOOL_NAMES:
        return False
    source = str((step.tool_input or {}).get("source") or "").strip().lower()
    return source in {"", "current_camera"}


def _extract_explicit_turn_command_from_query(user_query: str) -> str:
    clean_query = strip_runtime_header_from_text(user_query).strip()
    if not clean_query:
        return ""

    chinese_match = re.search(
        r"(?:(?:先|请先|请|麻烦先|麻烦)?\s*)?(?:原地)?(?P<direction>左转|右转)\s*(?P<degrees>\d+(?:\.\d+)?)\s*度",
        clean_query,
    )
    if chinese_match:
        direction = "left" if chinese_match.group("direction") == "左转" else "right"
        degrees = chinese_match.group("degrees")
        return f"Turn {direction} {degrees} degrees"

    english_match = re.search(
        r"\bturn(?: to)?(?: the)? (?P<direction>left|right)\s+(?P<degrees>\d+(?:\.\d+)?)\s*degrees?\b",
        clean_query,
        re.IGNORECASE,
    )
    if english_match:
        direction = english_match.group("direction").lower()
        degrees = english_match.group("degrees")
        return f"Turn {direction} {degrees} degrees"
    return ""


def _query_requests_navigation_mainline(user_query: str) -> bool:
    clean_query = strip_runtime_header_from_text(user_query).strip().lower()
    if not clean_query:
        return False
    markers = (
        "导航",
        "navigate",
    )
    return any(marker in clean_query for marker in markers)


def _query_requests_movement_mainline(user_query: str) -> bool:
    clean_query = strip_runtime_header_from_text(user_query).strip().lower()
    if not clean_query:
        return False

    chinese_markers = (
        "前往",
        "飞到",
        "飞往",
        "去往",
        "去到",
        "到达",
        "靠近",
        "接近",
    )
    if any(marker in clean_query for marker in chinese_markers):
        return True

    return bool(
        re.search(
            r"\b(?:go to|fly to|reach|approach|get to|move to)\b",
            clean_query,
            re.IGNORECASE,
        )
    )


def _has_flight_or_navigation_mainline(steps: list[PlanStep]) -> bool:
    action_task_ids = {
        DEFAULT_FLIGHT_TASK_ID,
        TRACKING_FLIGHT_TASK_ID,
        EXPLORATION_FLIGHT_TASK_ID,
        OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
        INDOOR_NAVIGATION_FLIGHT_TASK_ID,
    }
    return any(
        step.tool_name is None
        and normalize_flight_task_id(step.task_id) in action_task_ids
        and not _is_non_executable_condition_step(step)
        for step in steps
    )


def _build_query_movement_mainline_step(user_query: str) -> PlanStep | None:
    target = _extract_contextual_target_from_user_query(user_query)
    if not target:
        return None

    command = f"Reach the {target}"
    return PlanStep(
        title=_build_contextual_display_title(
            command,
            user_query,
            task_id=_DEFAULT_VLA_TASK_ID,
        ),
        task_id=_DEFAULT_VLA_TASK_ID,
        string=command,
    )


def _ensure_movement_mainline_for_query(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    if not steps or not _query_requests_movement_mainline(user_query):
        return steps
    if _has_flight_or_navigation_mainline(steps):
        return steps

    movement_step = _build_query_movement_mainline_step(user_query)
    if movement_step is None:
        return steps

    logger.info(
        "Inserted missing movement mainline step for action query: title=%s string=%s",
        movement_step.title,
        movement_step.string,
    )
    return [movement_step, *steps]


def _inject_explicit_visual_adjustment_step_from_query(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    if not steps or not any(_is_current_camera_visual_step(step) for step in steps):
        return steps
    if any(step.tool_name is None for step in steps):
        return steps

    turn_command = _extract_explicit_turn_command_from_query(user_query)
    if not turn_command:
        return steps

    return [
        PlanStep(
            title=_build_contextual_display_title(
                turn_command,
                user_query,
                task_id=_DEFAULT_VLA_TASK_ID,
            ),
            task_id=_DEFAULT_VLA_TASK_ID,
            string=turn_command,
        ),
        *steps,
    ]


def _looks_like_navigation_mainline_candidate(step: PlanStep) -> bool:
    if step.tool_name is not None:
        return False
    normalized_task_id = normalize_flight_task_id(step.task_id)
    if normalized_task_id not in {DEFAULT_FLIGHT_TASK_ID, OUTDOOR_NAVIGATION_FLIGHT_TASK_ID, INDOOR_NAVIGATION_FLIGHT_TASK_ID}:
        return False

    text = re.sub(r"\s+", " ", (step.string or step.title or "").strip())
    if not text:
        return False
    if _is_return_to_origin_command(text) or _is_return_to_previous_location_command(text):
        return False
    if parse_hover_duration_seconds(text) is not None:
        return False
    if _canonicalize_look_around_command(text) == "look around":
        return False

    lowered = text.lower()
    if _parse_reach_command(text) is not None:
        return True
    if text in ("智能导航", "GPS导航", "Indoor navigation", "Outdoor navigation", "Smart navigation"):
        return True
    return (
        text.startswith(("飞到", "前往", "去到", "到达", "导航", "智能导航", "GPS导航", "户外导航", "室内导航"))
        or lowered.startswith(("reach ", "navigate to ", "go to ", "fly to ", "navigation to ", "gps navigation to ", "indoor navigation to ", "outdoor navigation to ", "smart navigation to "))
    )


def _normalize_navigation_mainline_steps(
    steps: list[PlanStep],
    *,
    user_query: str,
    navigation_mode: str = "indoor",
    language: str = "zh",
) -> list[PlanStep]:
    logger.info("[导航模式] steps before navigation normalization: %s", steps)

    if not steps or not _query_requests_navigation_mainline(user_query):
        return steps

    is_english = language.lower().startswith("en")
    normalized_steps = list(steps)
    indexes_to_drop: set[int] = set()

    for index, step in enumerate(normalized_steps[:-1]):
        # 检查当前步骤是否为导航工具
        if ((step.tool_name or "").strip().lower() not in _NAVIGATION_TOOL_NAMES and normalize_flight_task_id(step.task_id) != MAP_SEARCH_FLIGHT_TASK_ID):
            continue

        next_step = normalized_steps[index + 1]
        if not _looks_like_navigation_mainline_candidate(next_step):
            continue

        destination = _extract_plan_step_destination(
            step,
            fallback_step=next_step,
        )
        logger.info("[导航模式] 索引%d: 提取的目标: %s", index, destination)

        if not destination:
            continue

        if navigation_mode == "outdoor":
            rewritten = f"Outdoor navigation to {destination}" if is_english else f"户外导航到{destination}"
            task_id = OUTDOOR_NAVIGATION_FLIGHT_TASK_ID
            indexes_to_drop.add(index)
        else:
            rewritten = f"Indoor navigation to {destination}" if is_english else f"室内导航到{destination}"
            task_id = INDOOR_NAVIGATION_FLIGHT_TASK_ID

        normalized_steps[index + 1] = PlanStep(
            title=rewritten,
            details=next_step.details,
            task_id=task_id,
            destination=destination,
            string=rewritten,
            resolved_string=next_step.resolved_string,
            tool_name=None,
            tool_input={},
            replan_instruction=next_step.replan_instruction,
        )

    if indexes_to_drop:
        logger.info(
            "[导航模式] 删除索引: %s, 原始=%s",
            indexes_to_drop,
            len(normalized_steps),
        )
        normalized_steps = [
            step for index, step in enumerate(normalized_steps)
            if index not in indexes_to_drop
        ]

    return normalized_steps


def _extract_plan_step_destination(
    step: PlanStep,
    *,
    fallback_step: PlanStep | None = None,
) -> str:
    # 只使用规划模型直接输出的 destination 字段，不再用正则或 tool_input 兜底猜测目的地。
    for candidate_step in (step, fallback_step):
        if candidate_step is None:
            continue
        destination = str(getattr(candidate_step, "destination", "") or "").strip()
        if destination:
            return destination
    logger.error(
        "[导航模式] 步骤缺少 destination 字段: title=%s string=%s task_id=%s",
        getattr(step, "title", ""),
        getattr(step, "string", ""),
        getattr(step, "task_id", ""),
    )
    return ""


def _ensure_outdoor_navigation_destination(
    step: PlanStep,
) -> PlanStep:
    if normalize_flight_task_id(step.task_id) != OUTDOOR_NAVIGATION_FLIGHT_TASK_ID:
        return step

    destination = _extract_plan_step_destination(step)
    if destination == str(getattr(step, "destination", "") or "").strip():
        return step

    return PlanStep(
        title=step.title,
        details=step.details,
        task_id=step.task_id,
        destination=destination,
        string=step.string,
        resolved_string=step.resolved_string,
        tool_name=step.tool_name,
        tool_input=dict(step.tool_input or {}),
        replan_instruction=step.replan_instruction,
    )


def _prune_redundant_navigation_followup_before_scene_vqa(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    if len(steps) < 3:
        return steps

    if _query_requests_navigation_mainline(user_query):
        return steps
    
    pruned_steps = list(steps)
    indexes_to_drop: set[int] = set()

    for index in range(2, len(pruned_steps)):
        step = pruned_steps[index]
        if not _is_current_camera_visual_step(step):
            continue

        previous_step = pruned_steps[index - 1]
        navigation_step = pruned_steps[index - 2]
        if previous_step.tool_name is not None:
            continue
        if (navigation_step.tool_name or "").strip().lower() not in _NAVIGATION_TOOL_NAMES:
            continue

        previous_target_hints = _collect_step_target_hints(previous_step)
        previous_kind, _ = _extract_object_target_from_command(previous_step.string or "")
        if previous_kind not in {"reach", "find", "search"}:
            continue
        if not previous_target_hints:
            continue

        prompt_text = str(
            (step.tool_input or {}).get("summary_instruction")
            or step.details
            or step.title
            or ""
        ).strip()
        if not prompt_text:
            continue
        if _text_mentions_target_hints(prompt_text, previous_target_hints):
            continue
        if _query_explicitly_requests_target_inspection(user_query, previous_target_hints):
            continue

        indexes_to_drop.add(index - 1)

    if not indexes_to_drop:
        return steps
    return [
        step for index, step in enumerate(pruned_steps) if index not in indexes_to_drop
    ]


def _step_targets_target_hint(step: PlanStep, target_hint: str) -> bool:
    if not target_hint:
        return False
    if _text_mentions_target_hints(step.string or "", [target_hint]):
        return True
    if _text_mentions_target_hints(step.title or "", [target_hint]):
        return True
    for hint in _collect_step_target_hints(step):
        if _text_mentions_target_hints(hint, [target_hint]) or _text_mentions_target_hints(
            target_hint,
            [hint],
        ):
            return True
    return False


def _step_is_turn_like_observation_adjustment(step: PlanStep) -> bool:
    command = re.sub(r"\s+", " ", (step.string or "").strip())
    title = re.sub(r"\s+", " ", (step.title or "").strip())
    if not command and not title:
        return False
    candidates = [command.lower(), title.lower()]
    english_patterns = (
        r"turn(?: to)?(?: the)? (?:left|right)\s+\d+(?:\.\d+)?\s*degrees?",
        r"turn around to look at .+",
        r"turn to look at .+",
    )
    if any(re.fullmatch(pattern, candidate, re.IGNORECASE) for candidate in candidates for pattern in english_patterns):
        return True
    return any(
        candidate.startswith(prefix)
        for candidate in (command, title)
        for prefix in ("转向", "转过去", "回头看", "回身看")
    )


def _step_is_immediately_followed_by_observation(
    steps: list[PlanStep],
    index: int,
) -> bool:
    for candidate in steps[index + 1 :]:
        if candidate.tool_name:
            normalized_tool_name = (candidate.tool_name or "").strip().lower()
            if normalized_tool_name in _VISION_TOOL_NAMES or normalized_tool_name in _OBSERVATION_SESSION_FINISH_TOOL_NAMES:
                return True
            continue
        return False
    return False


def _normalize_relative_observation_turn_steps(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    relative_target = _query_requests_relative_target_observation(user_query)
    if not relative_target:
        return steps

    if any(
        _step_targets_target_hint(step, relative_target)
        and not _step_is_turn_like_observation_adjustment(step)
        for step in steps
        if not step.tool_name
    ):
        return steps

    normalized_steps: list[PlanStep] = []
    for index, step in enumerate(steps):
        if (
            step.tool_name
            or not _step_is_turn_like_observation_adjustment(step)
            or not _step_is_immediately_followed_by_observation(steps, index)
        ):
            normalized_steps.append(step)
            continue

        rewritten_string = (
            f"飞到{relative_target}前方"
            if _contains_cjk(relative_target)
            else f"Reach in front of the {relative_target}"
        )
        rewritten_title = (
            f"飞到{relative_target}前方观察位"
            if _user_query_prefers_chinese_display(user_query) and _contains_cjk(relative_target)
            else _build_contextual_display_title(
                rewritten_string,
                user_query,
                task_id=step.task_id,
            )
        )
        normalized_steps.append(
            PlanStep(
                title=rewritten_title,
                details=step.details,
                task_id=_DEFAULT_VLA_TASK_ID,
                string=rewritten_string,
                resolved_string=step.resolved_string,
                tool_name=None,
                tool_input={},
                replan_instruction=step.replan_instruction,
            )
        )

    return normalized_steps

def _query_explicitly_requests_target_inspection(
    user_query: str,
    target_hints: list[str],
) -> bool:
    clean_query = strip_runtime_header_from_text(user_query).strip()
    if not clean_query:
        return False

    candidate_texts = [clean_query]
    observation_query = _extract_visual_observation_query(clean_query)
    if observation_query and observation_query not in candidate_texts:
        candidate_texts.append(observation_query)

    for hint in target_hints:
        escaped_hint = re.escape(hint.strip())
        if not escaped_hint:
            continue
        patterns = (
            rf"(?:观察|看看|看下|看一下|查看|识别|描述|分析|inspect|describe|observe)\s*{escaped_hint}(?:$|[，,；;。！？!?])",
            rf"(?:确认|检查|判断|check|verify|confirm).{{0,12}}(?:是不是|是否是|是否为|有没有|有无|是否有|whether|if).{{0,12}}{escaped_hint}",
            rf"{escaped_hint}.{{0,12}}(?:里|里面|内部|上面|表面|外面|标识|文字|logo|标签|颜色|形状|特征|编号|有没有|有无|是否有|是否存在|是不是|是否是|是否为|是什么|写着什么|写了什么|装着什么|inside|contains?|label|logo|markings?|text|color|shape|feature)",
        )
        if any(
            re.search(pattern, text, re.IGNORECASE)
            for text in candidate_texts
            for pattern in patterns
        ):
            return True
    return False


def _query_target_is_more_specific(
    query_target: str,
    existing_hints: list[str],
) -> bool:
    normalized_query_target = _normalize_target_hint_for_match(query_target)
    if not normalized_query_target:
        return False

    normalized_hints = [
        _normalize_target_hint_for_match(hint)
        for hint in existing_hints
        if _normalize_target_hint_for_match(hint)
    ]
    if not normalized_hints:
        return False
    if normalized_query_target in normalized_hints:
        return False
    return any(
        normalized_hint in normalized_query_target
        and len(normalized_query_target) > len(normalized_hint)
        for normalized_hint in normalized_hints
    )

def _is_non_executable_condition_step(step: PlanStep) -> bool:
    if step.tool_name:
        return False

    text = re.sub(r"\s+", " ", ((step.string or step.title or "")).strip())
    if not text:
        return False

    task_id = normalize_flight_task_id(step.task_id)
    if task_id not in {
        DEFAULT_FLIGHT_TASK_ID,
        TRACKING_FLIGHT_TASK_ID,
        EXPLORATION_FLIGHT_TASK_ID,
        OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
        VQA_FLIGHT_TASK_ID,
        TOOL_FLIGHT_TASK_ID,
        MAP_SEARCH_FLIGHT_TASK_ID,
        INDOOR_NAVIGATION_FLIGHT_TASK_ID,
    }:
        return True

    lowered = text.lower()
    if lowered.startswith("if ") and (" else " in lowered or " terminate" in lowered):
        return True
    if text.startswith("如果") and ("否则" in text or "终止" in text):
        return True
    return False


def _prune_non_executable_condition_steps(steps: list[PlanStep]) -> list[PlanStep]:
    pruned: list[PlanStep] = []
    for step in steps:
        if _is_non_executable_condition_step(step):
            logger.info(
                "Dropping non-executable conditional placeholder step: title=%s task_id=%s string=%s",
                step.title,
                step.task_id,
                step.string,
            )
            continue
        pruned.append(step)
    return pruned


def _contains_literal_explore(user_query: str) -> bool:
    return "探索" in strip_runtime_header_from_text(user_query)


def _is_environment_like_target(target: str) -> bool:
    normalized = re.sub(r"\s+", "", (target or "").strip())
    return normalized in {
        "环境",
        "整个环境",
        "周围环境",
        "周围",
        "现场",
        "园区",
        "区域",
    }


def _has_search_step(steps: list[PlanStep]) -> bool:
    for step in steps:
        for text in ((step.string or "").strip(), (step.title or "").strip()):
            if not text:
                continue
            if (
                re.fullmatch(_EXPLORATION_OBJECT_COMMAND_PATTERN, text, re.IGNORECASE)
                or re.fullmatch(
                    _LEGACY_EXPLORATION_OBJECT_COMMAND_PATTERN,
                    text,
                    re.IGNORECASE,
                )
                or re.fullmatch(
                    _EXPLORATION_ENVIRONMENT_COMMAND_PATTERN,
                    text,
                    re.IGNORECASE,
                )
                or text.startswith("探索")
            ):
                return True
    return False


def _is_pure_environment_exploration_query(user_query: str) -> bool:
    clean_query = strip_runtime_header_from_text(user_query).strip()
    if "探索" not in clean_query:
        return False
    query_target = _extract_exploration_target(clean_query)
    if _is_environment_like_target(query_target):
        return True
    if query_target != "target object":
        return False
    return bool(
        re.search(
            r"探索(?:整个环境|周围环境|周围|环境|现场|园区|区域)(?:[，。！？!?]|$)",
            clean_query,
        )
    )


def _extract_exploration_target(user_query: str) -> str:
    clean_query = strip_runtime_header_from_text(user_query).strip()
    if not clean_query:
        return "target object"

    for pattern in (
        r"(?:找到|找出|发现|搜索到|搜到)(.+?)(?:[，。！？!?]|$)",
        r"探索(?:整个环境|周围环境|周围|环境|现场|园区|区域)?(?:里|中|内)?(?:的)?(.+?)(?:[，。！？!?]|$)",
    ):
        match = re.search(pattern, clean_query)
        if not match:
            continue
        target = match.group(1).strip()
        target = re.sub(r"^(?:一个|一棵|一辆|一张|一把|一只)\s*", "", target)
        if target:
            return target

    return "target object"


def _extract_search_target_from_steps(steps: list[PlanStep]) -> str | None:
    for step in reversed(steps):
        command = re.sub(r"\s+", " ", (step.string or "").strip())
        if not command:
            continue

        reach_match = _parse_reach_command(command)
        if reach_match is not None:
            return reach_match.target

    return None


def _build_exploration_search_step(
    user_query: str,
    steps: list[PlanStep],
) -> PlanStep:
    search_target = _extract_search_target_from_steps(steps)
    query_target = _extract_exploration_target(user_query)
    search_command = _build_exploration_command(
        search_target or query_target,
        pure_environment=(
            not search_target
            and (_is_pure_environment_exploration_query(user_query) or query_target == "target object")
        ),
    )
    return PlanStep(
        title=_build_contextual_display_title(
            search_command,
            user_query,
            task_id=_EXPLORATION_TASK_ID,
        ),
        task_id=_EXPLORATION_TASK_ID,
        string=search_command,
    )


def _query_mentions_distance_constraint(user_query: str) -> bool:
    clean_query = strip_runtime_header_from_text(user_query).strip().lower()
    return bool(
        re.search(
            r"(\d+(?:\.\d+)?|[一二两三四五六七八九十半几]+)\s*(米|m|meter|meters|cm|厘米|公分)",
            clean_query,
            re.IGNORECASE,
        )
    )


def _chinese_number_to_int(text: str) -> int | None:
    mapping = {
        "零": 0,
        "一": 1,
        "二": 2,
        "两": 2,
        "三": 3,
        "四": 4,
        "五": 5,
        "六": 6,
        "七": 7,
        "八": 8,
        "九": 9,
    }
    units = {"十": 10, "百": 100, "千": 1000}
    if not text:
        return None
    total = 0
    num = 0
    for char in text:
        if char in mapping:
            num = mapping[char]
        elif char in units:
            unit = units[char]
            if num == 0:
                num = 1
            total += num * unit
            num = 0
        else:
            return None
    total += num
    return total if total > 0 else None


def _extract_query_max_distance_m(user_query: str) -> float | None:
    clean_query = strip_runtime_header_from_text(user_query).strip().lower()
    if not clean_query:
        return None

    # 优先匹配带"周围/附近/周边/范围/半径/内/以内"等限定的距离
    context_patterns = (
        r"(?:周围|附近|周边|范围|半径)\s*"
        r"(?P<num>\d+(?:\.\d+)?|[一二两三四五六七八九十百千两半几]+)\s*"
        r"(?P<unit>公里|千米|km|米|m|meter|meters|厘米|cm)"
        r"(?:内|以内)?",
        r"(?P<num>\d+(?:\.\d+)?|[一二两三四五六七八九十百千两半几]+)\s*"
        r"(?P<unit>公里|千米|km|米|m|meter|meters|厘米|cm)"
        r"(?:内|以内)",
    )
    for pattern in context_patterns:
        match = re.search(pattern, clean_query, re.IGNORECASE)
        if not match:
            continue
        num_text = match.group("num")
        unit = match.group("unit")
        value: float | None = None
        try:
            value = float(num_text)
        except Exception:
            value = _chinese_number_to_int(num_text)
        if value is None:
            continue
        if unit in {"公里", "千米", "km"}:
            return float(value) * 1000.0
        if unit in {"厘米", "cm"}:
            return float(value) / 100.0
        return float(value)

    return None


def _inject_navigation_max_distance(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    max_distance_m = _extract_query_max_distance_m(user_query)
    if max_distance_m is None:
        return steps
    normalized_steps: list[PlanStep] = []
    for step in steps:
        tool_name = (step.tool_name or "").strip().lower()
        if tool_name not in _NAVIGATION_TOOL_NAMES:
            normalized_steps.append(step)
            continue
        tool_input = dict(step.tool_input or {})
        if "max_distance" not in tool_input and "max_distance_m" not in tool_input:
            tool_input["max_distance"] = max_distance_m
        normalized_steps.append(
            PlanStep(
                title=step.title,
                details=step.details,
                task_id=step.task_id,
                string=step.string,
                resolved_string=step.resolved_string,
                tool_name=step.tool_name,
                tool_input=tool_input,
                replan_instruction=step.replan_instruction,
            )
        )
    return normalized_steps


def _query_mentions_front_relation(user_query: str) -> bool:
    clean_query = strip_runtime_header_from_text(user_query).strip().lower()
    markers = (
        "前方",
        "前面",
        "正前方",
        "前侧",
        "in front of",
        "front of",
    )
    return any(marker in clean_query for marker in markers)


def _query_mentions_side_relation(user_query: str, side: str) -> bool:
    clean_query = strip_runtime_header_from_text(user_query).strip().lower()
    if side.lower() == "left":
        markers = ("左侧", "左边", "左手边", "left side", "to the left of")
    else:
        markers = ("右侧", "右边", "右手边", "right side", "to the right of")
    return any(marker in clean_query for marker in markers)


def _query_explicitly_mentions_origin(user_query: str) -> bool:
    clean_query = strip_runtime_header_from_text(user_query).strip().lower()
    if not clean_query:
        return False
    markers = (
        "原点",
        "起点",
        "出发点",
        "起飞点",
        "origin",
        "start point",
        "starting point",
        "home point",
        "homepoint",
    )
    return any(marker in clean_query for marker in markers)


def _query_requests_return(user_query: str) -> bool:
    clean_query = strip_runtime_header_from_text(user_query).strip().lower()
    if not clean_query:
        return False
    markers = (
        "返回",
        "回去",
        "回来",
        "回到",
        "return",
        "go back",
        "come back",
        "back here",
    )
    return any(marker in clean_query for marker in markers)


def _query_requests_roundtrip_guidance(user_query: str) -> bool:
    clean_query = strip_runtime_header_from_text(user_query).strip().lower()
    if not clean_query:
        return False

    direct_markers = (
        "回来带我过去",
        "回来带我去",
        "回来带路过去",
        "回来带路",
        "回来带我到",
        "带我过去",
        "带我去",
        "带路过去",
        "lead me there",
        "guide me there",
        "bring me there",
        "take me there",
    )
    if any(marker in clean_query for marker in direct_markers):
        return True

    has_return = any(
        marker in clean_query
        for marker in ("回来", "回去", "回到", "return", "come back", "go back")
    )
    has_guidance = any(
        marker in clean_query
        for marker in ("带我", "带路", "lead me", "guide me", "bring me", "take me")
    )
    return has_return and has_guidance


def _canonicalize_object_target(text: str) -> str:
    normalized = re.sub(r"\s+", " ", (text or "").strip()).lower()
    return re.sub(r"^(?:the|a|an)\s+", "", normalized)


def _extract_object_target_from_command(command: str) -> tuple[str | None, str | None]:
    normalized = re.sub(r"\s+", " ", (command or "").strip())
    if not normalized:
        return None, None

    reach_match = _parse_reach_command(normalized)
    if reach_match is not None:
        return "reach", reach_match.target

    patterns: tuple[tuple[str, str, int], ...] = (
        (r"Find the (.+)", "find", 1),
        (r"Search the (.+)", "search", 1),
        (r"Return to (?!previous location$|origin$)(?:the )?(.+)", "return_object", 1),
    )
    for pattern, kind, group_idx in patterns:
        match = re.fullmatch(pattern, normalized, re.IGNORECASE)
        if match:
            return kind, match.group(group_idx).strip()
    return None, None


def _normalize_query_driven_tracking_steps(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    query = re.sub(r"\s+", " ", strip_runtime_header_from_text(user_query).strip())
    if not query or _contains_cjk(query):
        return steps
    if any(
        is_tracking_command_text(step.string) or is_tracking_command_text(step.title)
        for step in steps
        if not step.tool_name
    ):
        return steps

    match = re.search(
        r"\b(?P<verb>track|follow)\s+(?:the\s+)?(?P<target>[^,.!?;]+?)"
        r"(?:\s+(?:for\s+\d+(?:\.\d+)?\s*(?:seconds?|secs?|sec|s|minutes?|mins?|min)|continuously|constantly|for me|for a while|please))?$",
        query,
        re.IGNORECASE,
    )
    if not match:
        return steps

    verb = match.group("verb").strip().lower()
    target = match.group("target").strip()
    if not target:
        return steps

    command = f"{'Follow' if verb == 'follow' else 'Track'} the {target}"
    target_key = _canonicalize_object_target(target)
    normalized_steps: list[PlanStep] = []
    rewritten = False

    for step in steps:
        if rewritten or step.tool_name:
            normalized_steps.append(step)
            continue

        kind, step_target = _extract_object_target_from_command(step.string or "")
        if kind not in {"reach", "find", "search"} or not step_target:
            normalized_steps.append(step)
            continue
        step_target_key = _canonicalize_object_target(step_target)
        if not target_key or target_key not in step_target_key:
            normalized_steps.append(step)
            continue

        normalized_steps.append(
            PlanStep(
                title=_build_contextual_display_title(
                    command,
                    user_query,
                    task_id=TRACKING_FLIGHT_TASK_ID,
                ),
                details=step.details,
                task_id=TRACKING_FLIGHT_TASK_ID,
                string=command,
                resolved_string=step.resolved_string,
                tool_name=None,
                tool_input={},
                replan_instruction=step.replan_instruction,
            )
        )
        rewritten = True

    return normalized_steps


def _extract_primary_object_target_from_steps(steps: list[PlanStep]) -> str | None:
    for step in steps:
        kind, target = _extract_object_target_from_command(step.string or "")
        if kind in {"reach", "find", "search", "return_object"} and target:
            return target
    return None


def _is_return_to_origin_command(command: str) -> bool:
    normalized = re.sub(r"\s+", " ", (command or "").strip())
    return bool(re.fullmatch(r"Return to origin", normalized, re.IGNORECASE))


def _is_return_to_previous_location_command(command: str) -> bool:
    normalized = re.sub(r"\s+", " ", (command or "").strip())
    return bool(
        re.fullmatch(
            r"Return to previous location",
            normalized,
            re.IGNORECASE,
        )
    )


def _rewrite_plan_step_command(step: PlanStep, rewritten: str) -> PlanStep:
    return PlanStep(
        title=rewritten,
        details=step.details,
        task_id=step.task_id,
        string=rewritten,
        resolved_string=step.resolved_string,
        tool_name=step.tool_name,
        tool_input=dict(step.tool_input or {}),
        replan_instruction=step.replan_instruction,
    )

def _normalize_contextual_return_steps(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    if not steps:
        return steps

    prefer_previous_location = (
        _query_requests_return(user_query)
        and not _query_explicitly_mentions_origin(user_query)
    )
    roundtrip_guidance = _query_requests_roundtrip_guidance(user_query)
    target = _extract_primary_object_target_from_steps(steps) if roundtrip_guidance else None
    target_key = _canonicalize_object_target(target or "")

    normalized_steps: list[PlanStep] = []
    seen_return_step = False
    rewrote_guidance_leg = False

    for step in steps:
        command = re.sub(r"\s+", " ", (step.string or "").strip())
        if not command:
            normalized_steps.append(step)
            continue

        rewritten = command
        if prefer_previous_location and _is_return_to_origin_command(command):
            rewritten = "Return to previous location"
            seen_return_step = True
        elif (
            _is_return_to_previous_location_command(command)
            or _is_return_to_origin_command(command)
        ):
            seen_return_step = True

        if roundtrip_guidance and target_key and seen_return_step:
            kind, candidate = _extract_object_target_from_command(rewritten)
            candidate_key = _canonicalize_object_target(candidate or "")
            if kind == "return_object" and candidate_key == target_key:
                rewrote_guidance_leg = True
            elif (
                not rewrote_guidance_leg
                and kind in {"reach", "find", "search"}
                and candidate_key == target_key
            ):
                rewritten = f"Return to {target}"
                rewrote_guidance_leg = True

        if rewritten == command:
            normalized_steps.append(step)
            continue
        normalized_steps.append(_rewrite_plan_step_command(step, rewritten))

    return normalized_steps


def _normalize_unspecified_reach_constraints(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    if _query_mentions_distance_constraint(user_query):
        return steps

    normalized_steps: list[PlanStep] = []
    for step in steps:
        command = re.sub(r"\s+", " ", (step.string or "").strip())
        if not command:
            normalized_steps.append(step)
            continue

        rewritten = command
        reach_match = _parse_reach_command(command)
        if (
            reach_match is not None
            and reach_match.distance_m is not None
            and reach_match.relation == "front"
        ):
            rewritten = (
                f"Reach in front of the {reach_match.target}"
                if _query_mentions_front_relation(user_query)
                else f"Reach the {reach_match.target}"
            )
        elif (
            reach_match is not None
            and reach_match.distance_m is not None
            and reach_match.relation in {"left", "right"}
        ):
            rewritten = (
                f"Reach the {reach_match.relation} side of the {reach_match.target}"
                if _query_mentions_side_relation(user_query, reach_match.relation)
                else f"Reach the {reach_match.target}"
            )

        if rewritten == command:
            normalized_steps.append(step)
            continue
        normalized_steps.append(_rewrite_plan_step_command(step, rewritten))

    return normalized_steps


async def _review_execution_plan_with_model(
    model: Any,
    formatter: Any,
    *,
    user_query: str,
    env_context: str,
    system_prompt: str,
    max_steps: int,
    plan: ExecutionPlan,
    language: str = "zh",
) -> ExecutionPlan:
    messages = _build_plan_review_messages(
        user_query,
        env_context=env_context,
        system_prompt=system_prompt,
        max_steps=max_steps,
        plan=plan,
        language=language,
    )
    prompt = await formatter.format(messages)
    response = await model(prompt)
    return _parse_execution_plan_response(response, user_query=user_query)


def _ensure_exploration_steps(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    if not _contains_literal_explore(user_query):
        return steps
    if _has_search_step(steps):
        return steps

    next_steps = list(steps)
    if not next_steps:
        next_steps.append(
            PlanStep(
                title="起飞",
                task_id=_DEFAULT_VLA_TASK_ID,
                string="Takeoff",
            )
        )
    next_steps.append(_build_exploration_search_step(user_query, next_steps))
    return next_steps


def _normalize_execution_plan_step(
    step: PlanStep,
    *,
    user_query: str,
    language: str = "zh",
) -> PlanStep:
    title = (step.title or "").strip()
    details = (step.details or "").strip()
    string = (step.string or "").strip()
    resolved_string = (step.resolved_string or "").strip()
    tool_name = (step.tool_name or "").strip() or None
    tool_input = dict(step.tool_input or {})
    replan_instruction = (step.replan_instruction or "").strip()

    fallback_text = string or title or (tool_name or "")
    normalized_step = PlanStep(
        title=title or fallback_text,
        details=details,
        task_id=normalize_flight_task_id(step.task_id),
        destination=str(getattr(step, "destination", "") or "").strip(),
        string=fallback_text,
        resolved_string=resolved_string,
        tool_name=tool_name,
        tool_input=tool_input,
        replan_instruction=replan_instruction,
    )
    normalized_step = _normalize_tool_plan_step(normalized_step)
    normalized_step = _normalize_pseudo_flight_tool_step(
        normalized_step,
        user_query=user_query,
    )
    normalized_step = _normalize_hover_plan_step(normalized_step)
    normalized_step = _normalize_look_around_plan_step(
        normalized_step,
        user_query=user_query,
    )

    if normalized_step.tool_name:
        normalized_step = _normalize_query_driven_visual_tool_step(
            normalized_step,
            user_query=user_query,
            language=language,
        )
        return normalized_step

    normalized_string = (normalized_step.string or "").strip()
    normalized_title = (normalized_step.title or "").strip()
    resolved_task_id = _resolve_plan_task_id(
        normalized_step.task_id,
        string=normalized_string,
        title=normalized_title,
        user_query=user_query,
    )
    contextual_title = _build_contextual_display_title(
        normalized_string or normalized_title,
        user_query,
        task_id=resolved_task_id,
    )
    if (
        not normalized_title
        or normalized_title == normalized_string
        or (
            _user_query_prefers_chinese_display(user_query)
            and _contains_ascii_word(normalized_title)
        )
    ):
        normalized_title = contextual_title
    final_string = normalized_string or normalized_title
    if (
        resolved_task_id == INDOOR_NAVIGATION_FLIGHT_TASK_ID
        and _user_query_prefers_chinese_display(user_query)
        and _contains_cjk(normalized_title)
    ):
        title_target = _extract_action_target_from_text(normalized_title)
        string_target = _extract_action_target_from_text(final_string)
        if title_target and (not string_target or not _contains_cjk(string_target)):
            final_string = normalized_title

    return PlanStep(
        title=normalized_title or normalized_string,
        details=normalized_step.details,
        task_id=resolved_task_id,
        destination=(
            _extract_plan_step_destination(normalized_step)
            if resolved_task_id
            in (
                OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
                MAP_SEARCH_FLIGHT_TASK_ID,
                INDOOR_NAVIGATION_FLIGHT_TASK_ID,
            )
            else ""
        ),
        string=final_string,
        resolved_string=normalized_step.resolved_string,
        tool_name=None,
        tool_input={},
        replan_instruction=normalized_step.replan_instruction,
    )

def _query_requests_roundtrip_observation_summary(user_query: str) -> bool:
    normalized = re.sub(
        r"\s+",
        " ",
        strip_runtime_header_from_text(user_query).strip(),
    ).lower()
    if not normalized:
        return False

    route_markers = ("路上", "沿途", "途中", "过程", "journey", "on the way")
    return_markers = ("返航", "return to origin", "返回起点", "回到起点")
    return any(marker in normalized for marker in route_markers) and any(
        marker in normalized for marker in return_markers
    )


def _normalize_single_observation_session_around_flight_steps(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    if not steps:
        return steps
    if not (
        _query_requests_full_process_recording(user_query)
        or _query_requests_roundtrip_observation_summary(user_query)
    ):
        return steps

    start_indexes = [
        index for index, step in enumerate(steps)
        if _is_observation_session_start_step(step)
    ]
    finish_indexes = [
        index for index, step in enumerate(steps)
        if _is_observation_session_finish_step(step)
    ]
    if len(start_indexes) != 1 or len(finish_indexes) != 1:
        return steps

    start_index = start_indexes[0]
    finish_index = finish_indexes[0]
    start_step = steps[start_index]
    finish_step = steps[finish_index]
    start_key = _get_observation_key(start_step)
    finish_key = _get_observation_key(finish_step)
    if start_key and finish_key and start_key != finish_key:
        return steps

    remaining_steps = [
        step.model_copy(deep=True)
        for index, step in enumerate(steps)
        if index not in {start_index, finish_index}
    ]
    flight_indexes = [
        index
        for index, step in enumerate(remaining_steps)
        if step.tool_name is None and not _is_non_executable_condition_step(step)
    ]
    if not flight_indexes:
        return steps

    first_flight_index = flight_indexes[0]
    last_flight_index = flight_indexes[-1]
    return (
        remaining_steps[:first_flight_index]
        + [start_step.model_copy(deep=True)]
        + remaining_steps[first_flight_index : last_flight_index + 1]
        + [finish_step.model_copy(deep=True)]
        + remaining_steps[last_flight_index + 1 :]
    )


def _prune_observation_session_redundant_steps(
    steps: list[PlanStep],
    *,
    user_query: str,
) -> list[PlanStep]:
    if not steps:
        return steps
    if not (
        _query_requests_full_process_recording(user_query)
        or _query_requests_roundtrip_observation_summary(user_query)
    ):
        return steps

    has_observation_session = any(
        _is_observation_session_start_step(step) or _is_observation_session_finish_step(step)
        for step in steps
    )
    if not has_observation_session:
        return steps

    pruned_steps: list[PlanStep] = []
    for step in steps:
        if step.tool_name is not None:
            pruned_steps.append(step)
            continue

        command_text = re.sub(r"\s+", " ", (step.string or step.title or "").strip())
        if not command_text:
            continue
        if is_hover_command_text(command_text) and not re.search(
            r"(?:悬停|hover)",
            strip_runtime_header_from_text(user_query),
            re.IGNORECASE,
        ):
            continue
        if (
            _canonicalize_look_around_command(command_text) == "look around"
            and not _query_requests_look_around(user_query)
        ):
            continue
        pruned_steps.append(step)
    return pruned_steps


def _normalize_execution_plan_steps(
    steps: list[PlanStep],
    *,
    user_query: str,
    navigation_mode: str = "indoor",
    language: str = "zh",
) -> list[PlanStep]:
    # 逐步归一化每个步骤，过滤空步骤
    normalized_steps = [
        _normalize_execution_plan_step(step, user_query=user_query, language=language)
        for step in steps
        if (
            (step.title or "").strip()
            or (step.details or "").strip()
            or (step.string or "").strip()
            or (step.tool_name or "").strip()
        )
    ]
    # 归一化上下文相关的返回步骤
    normalized_steps = _normalize_contextual_return_steps(
        normalized_steps,
        user_query=user_query,
    )
    # Align English "track/follow ..." requests with the tracking ROS task.
    normalized_steps = _normalize_query_driven_tracking_steps(
        normalized_steps,
        user_query=user_query,
    )
    # 归一化未指定的到达约束
    normalized_steps = _normalize_unspecified_reach_constraints(
        normalized_steps,
        user_query=user_query,
    )
    # 注入导航最大距离参数（从用户查询中提取"周围XX米"等信息）
    normalized_steps = _inject_navigation_max_distance(
        normalized_steps,
        user_query=user_query,
    )
    # 确保探索步骤的完整性
    normalized_steps = _ensure_exploration_steps(
        normalized_steps,
        user_query=user_query,
    )
    # 归一化导航主线步骤
    normalized_steps = _normalize_navigation_mainline_steps(
        normalized_steps,
        user_query=user_query,
        navigation_mode=navigation_mode,
        language=language,
    )
    # 从查询中注入显式的视觉调整步骤（如"转向"）
    normalized_steps = _inject_explicit_visual_adjustment_step_from_query(
        normalized_steps,
        user_query=user_query,
    )
    # 如果需要，追加视觉分析步骤
    if _should_append_visual_analysis_step(user_query, normalized_steps):
        normalized_steps = normalized_steps + [_build_visual_analysis_step(user_query, language)]
    # 确保查询驱动的工具重规划指令
    normalized_steps = _ensure_query_driven_tool_replan(
        normalized_steps,
        user_query=user_query,
    )
    # 对于无条件查询，删除重规划指令
    normalized_steps = _drop_replan_instructions_for_unconditional_query(
        normalized_steps,
        user_query=user_query,
    )
    # 升级旧版后台观察步骤
    normalized_steps = _upgrade_legacy_background_observation_steps(normalized_steps)
    # 确保观察会话有结束步骤
    normalized_steps = _ensure_observation_session_finish_steps(normalized_steps)
    # 归一化单个观察会话围绕飞行步骤
    normalized_steps = _normalize_single_observation_session_around_flight_steps(
        normalized_steps,
        user_query=user_query,
    )
    # 归一化全过程录制观察会话
    normalized_steps = _normalize_full_process_recording_observation_session(
        normalized_steps,
        user_query=user_query,
    )
    # 归一化相对观察转向步骤
    normalized_steps = _normalize_relative_observation_turn_steps(
        normalized_steps,
        user_query=user_query,
    )
    # 删除场景视觉问答前的冗余导航后续步骤
    normalized_steps = _prune_redundant_navigation_followup_before_scene_vqa(
        normalized_steps,
        user_query=user_query,
    )
    # 确保场景图导航链的完整性
    normalized_steps = ensure_scene_graph_navigation_chain(
        normalized_steps,
        user_query=user_query,
        build_step=PlanStep,
    )
    # 删除观察会话中的冗余步骤
    normalized_steps = _prune_observation_session_redundant_steps(
        normalized_steps,
        user_query=user_query,
    )
    # 删除不可执行的条件步骤
    normalized_steps = _prune_non_executable_condition_steps(normalized_steps)
    # 删除重规划触发后的立即分支步骤
    normalized_steps = _prune_immediate_branch_steps_after_replan_trigger(
        normalized_steps,
    )
    # 对"前往/飞到/靠近"等动作请求做硬兜底，避免模型只生成视觉工具而没有飞行主线。
    normalized_steps = _ensure_movement_mainline_for_query(
        normalized_steps,
        user_query=user_query,
    )
    normalized_steps = [
        _ensure_outdoor_navigation_destination(step)
        for step in normalized_steps
    ]
    return normalized_steps


def _extract_visual_observation_query(user_query: str) -> str:
    clean_query = strip_runtime_header_from_text(user_query).strip()
    if not clean_query:
        return ""

    conditional_match = re.search(r"(?:如果|\bif\b)", clean_query, re.IGNORECASE)
    if conditional_match:
        clean_query = clean_query[: conditional_match.start()].rstrip("，,；;。 ")

    observation_markers = (
        "看一下",
        "看一眼",
        "看下",
        "看看",
        "观察",
        "确认",
        "检查",
        "判断",
        "识别",
        "分析",
        "数一下",
        "数数",
        "统计",
        "读取",
        "看",
    )
    marker_positions = [
        clean_query.rfind(marker) for marker in observation_markers
    ]
    last_marker = max(marker_positions)
    if last_marker > 0:
        clean_query = clean_query[last_marker:]

    clean_query = re.sub(
        r"^(?:然后|再|并且|并|接着|随后|接下来)\s*",
        "",
        clean_query,
    ).strip()
    return clean_query or strip_runtime_header_from_text(user_query).strip()


def _query_contains_motion_execution_intent(user_query: str) -> bool:
    clean_query = strip_runtime_header_from_text(user_query).strip().lower()
    if not clean_query:
        return False
    markers = (
        "前进",
        "后退",
        "左转",
        "右转",
        "转向",
        "转过去",
        "回头看",
        "移动",
        "飞到",
        "飞往",
        "前往",
        "导航",
        "到达",
        "起飞",
        "降落",
        "探索",
        "跟踪",
        "reach ",
        "move ",
        "turn ",
        "navigate",
        "takeoff",
        "landing",
    )
    return any(marker in clean_query for marker in markers)


def _extract_query_branch_text(user_query: str) -> str:
    clean_query = strip_runtime_header_from_text(user_query).strip()
    if not clean_query:
        return ""

    match = _QUERY_BRANCH_START_RE.search(clean_query)
    if not match:
        return ""
    return clean_query[match.start() :].strip("，,；;。！？!? ")


def _branch_text_has_non_branch_prefix(text: str) -> bool:
    normalized = strip_runtime_header_from_text(text).strip("，,；;。！？!? ")
    if not normalized:
        return False
    match = _QUERY_BRANCH_START_RE.search(normalized)
    if not match:
        return False
    prefix = normalized[: match.start()].strip("，,；;。！？!? ")
    if not prefix:
        return False
    return not _looks_like_runtime_battery_reporting_prefix(prefix)


def _looks_like_runtime_battery_reporting_prefix(text: str) -> bool:
    normalized = strip_runtime_header_from_text(text).strip("，,；;。！？!? ")
    if not normalized:
        return False

    normalized_lower = normalized.lower()
    mentions_battery = any(
        marker in normalized_lower
        for marker in ("电量", "电压", "battery", "voltage")
    ) or bool(
        re.search(r"(?:多少|几).{0,2}(?:电|v|伏)", normalized_lower)
    )
    if not mentions_battery:
        return False

    if any(hint in normalized_lower for hint in _ACTION_OUTCOME_HINTS):
        return False

    if re.fullmatch(
        r"(?:请|请你|麻烦|麻烦你|帮我|请帮我|please)?"
        r"(?:先)?"
        r"(?:检查|查看|确认|读取|获取|check|verify|get|read|show|tell me)?"
        r"(?:一下| the)?"
        r"(?:当前|现在|current|now)?"
        r"(?:无人机|drone|uav|aircraft)?"
        r"(?:的|'s)?"
        r"(?:电量|电压|battery|voltage)(?: level| status)?",
        normalized_lower,
    ):
        return True

    return (
        any(hint in normalized_lower for hint in _REPORTING_OUTCOME_HINTS)
        or any(hint in normalized_lower for hint in _COUNTING_OUTCOME_HINTS)
        or bool(
            re.search(
                r"(?:是多少|是几|多少电|几v|几伏|what(?:'s| is)|how much)",
                normalized_lower,
            )
        )
    )


def _split_query_branch_clauses(user_query: str) -> list[str]:
    branch_text = _extract_query_branch_text(user_query)
    if not branch_text:
        return []

    matches = list(_QUERY_BRANCH_START_RE.finditer(branch_text))
    if not matches:
        return []

    clauses: list[str] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(branch_text)
        clause = branch_text[match.start() : end].strip("，,；;。！？!? ")
        if clause:
            clauses.append(clause)
    return clauses


def _extract_branch_outcome_text(clause: str) -> str:
    normalized = strip_runtime_header_from_text(clause).strip()
    if not normalized:
        return ""

    zh_match = re.match(
        r"^(?:如果|若|要是|假如)\s*.+?(?:，|,|则|就)\s*(.+)$",
        normalized,
    )
    if zh_match:
        return zh_match.group(1).strip()

    zh_else_match = re.match(r"^(?:否则|不然)\s*(.+)$", normalized)
    if zh_else_match:
        return zh_else_match.group(1).strip()

    en_match = re.match(
        r"^if\b.+?(?:,|\bthen\b)\s*(.+)$",
        normalized,
        re.IGNORECASE,
    )
    if en_match:
        return en_match.group(1).strip()

    en_else_match = re.match(r"^otherwise\b\s*(.+)$", normalized, re.IGNORECASE)
    if en_else_match:
        return en_else_match.group(1).strip()

    return normalized


def _looks_like_reporting_outcome(text: str) -> bool:
    normalized = strip_runtime_header_from_text(text).strip().lower()
    if not normalized:
        return False

    has_reporting_hint = any(hint in normalized for hint in _REPORTING_OUTCOME_HINTS)
    has_action_hint = any(hint in normalized for hint in _ACTION_OUTCOME_HINTS)
    return has_reporting_hint and not has_action_hint


def _extract_reporting_followup_clauses(user_query: str) -> list[str]:
    clauses: list[str] = []
    for clause in _split_query_branch_clauses(user_query):
        outcome = _extract_branch_outcome_text(clause)
        if _looks_like_reporting_outcome(outcome):
            clauses.append(clause)
    return clauses


def _extract_execution_followup_clauses(user_query: str) -> list[str]:
    clauses: list[str] = []
    for clause in _split_query_branch_clauses(user_query):
        outcome = _extract_branch_outcome_text(clause)
        if not outcome:
            continue
        if _looks_like_reporting_outcome(outcome):
            continue
        clauses.append(clause)
    return clauses


def _format_battery_voltage_text(voltage: float) -> str:
    return f"{voltage:g}V"


def _voltage_to_percentage(voltage: float) -> int:
    """Convert battery voltage to percentage using the same formula as frontend."""
    BATTERY_VOLTAGE_MAX = 25.2
    BATTERY_VOLTAGE_MIN = 17.3
    BATTERY_PERCENTAGE_EXPONENT = 0.9

    if voltage >= BATTERY_VOLTAGE_MAX:
        return 100
    if voltage <= BATTERY_VOLTAGE_MIN:
        return 0

    linear_ratio = (voltage - BATTERY_VOLTAGE_MIN) / (BATTERY_VOLTAGE_MAX - BATTERY_VOLTAGE_MIN)
    percentage = (1 - pow(1 - linear_ratio, BATTERY_PERCENTAGE_EXPONENT)) * 100

    return round(percentage)


def _extract_runtime_battery_voltage(user_query: str) -> float | None:
    first_line = str(user_query or "").splitlines()[0] if user_query else ""
    if not first_line:
        return None

    match = _RUNTIME_BATTERY_HEADER_RE.match(first_line.strip())
    if not match:
        return None

    raw_value = str(match.group("value") or "").strip()
    if not raw_value or raw_value.lower() in {"未知", "unknown"}:
        return None

    try:
        voltage = float(raw_value)
    except ValueError:
        return None
    return voltage if voltage > 0 else None


def _extract_branch_condition_text(clause: str) -> str:
    normalized = strip_runtime_header_from_text(clause).strip()
    if not normalized:
        return ""

    zh_match = re.match(
        r"^(?:如果|若|要是|假如)\s*(.+?)(?:，|,|则|就|请)\s*.+$",
        normalized,
    )
    if zh_match:
        return zh_match.group(1).strip()

    en_match = re.match(
        r"^if\b\s*(.+?)(?:,|\bthen\b)\s*.+$",
        normalized,
        re.IGNORECASE,
    )
    if en_match:
        return en_match.group(1).strip()

    return ""


def _parse_runtime_battery_condition(
    clause: str,
) -> tuple[str, float, bool] | None:
    condition_text = _extract_branch_condition_text(clause)
    if not condition_text:
        return None

    match = _BATTERY_CONDITION_CLAUSE_RE.match(condition_text)
    if not match:
        return None

    operator = str(match.group("op") or "").strip().lower()
    threshold_raw = str(match.group("threshold") or "").strip()
    field = str(match.group("field") or "").strip()
    unit = str(match.group("unit") or "").strip().lower()

    if not operator or not threshold_raw:
        return None

    try:
        threshold = float(threshold_raw)
    except ValueError:
        return None
    if threshold <= 0:
        return None

    is_percentage = True
    if unit in {"%", "percent"}:
        is_percentage = True
    elif unit in {"v", "伏", "伏特"}:
        is_percentage = False
    elif field in {"电压", "voltage"}:
        is_percentage = False
    elif field in {"电量", "battery"}:
        is_percentage = True

    return operator, threshold, is_percentage


def _evaluate_runtime_battery_condition(
    battery_voltage: float,
    operator: str,
    threshold: float,
    is_percentage: bool,
) -> bool:
    """Evaluate battery condition.

    Args:
        battery_voltage: Current battery voltage in V
        operator: Comparison operator
        threshold: Threshold value (percentage or voltage)
        is_percentage: If True, threshold is percentage; if False, threshold is voltage
    """
    # Convert to same unit for comparison
    if is_percentage:
        # Convert voltage to percentage for comparison
        current_value = _voltage_to_percentage(battery_voltage)
        threshold_value = threshold
    else:
        # Compare voltage directly
        current_value = battery_voltage
        threshold_value = threshold

    if operator in {"<", "低于", "小于", "少于", "不足", "below", "less than", "lower than", "under"}:
        return current_value < threshold_value
    if operator in {"<=", "不高于", "不超过", "至多", "最多", "at most"}:
        return current_value <= threshold_value
    if operator in {">", "高于", "大于", "超过", "above", "greater than", "higher than", "over"}:
        return current_value > threshold_value
    if operator in {">=", "不低于", "不少于", "至少", "最少", "at least"}:
        return current_value >= threshold_value
    if operator in {"=", "等于"}:
        return current_value == threshold_value
    return False


def _describe_runtime_battery_condition(operator: str, threshold: float, is_percentage: bool) -> str:
    """Describe battery condition in human-readable format."""
    if is_percentage:
        threshold_text = f"{threshold:g}%"
    else:
        threshold_text = _format_battery_voltage_text(threshold)

    normalized = operator.lower()
    mapping = {
        "<": f"低于 {threshold_text}",
        "低于": f"低于 {threshold_text}",
        "小于": f"低于 {threshold_text}",
        "少于": f"低于 {threshold_text}",
        "不足": f"低于 {threshold_text}",
        "<=": f"不高于 {threshold_text}",
        "不高于": f"不高于 {threshold_text}",
        "不超过": f"不高于 {threshold_text}",
        "至多": f"不高于 {threshold_text}",
        "最多": f"不高于 {threshold_text}",
        ">": f"高于 {threshold_text}",
        "高于": f"高于 {threshold_text}",
        "大于": f"高于 {threshold_text}",
        "超过": f"高于 {threshold_text}",
        ">=": f"不低于 {threshold_text}",
        "不低于": f"不低于 {threshold_text}",
        "不少于": f"不低于 {threshold_text}",
        "至少": f"不低于 {threshold_text}",
        "最少": f"不低于 {threshold_text}",
        "=": f"等于 {threshold_text}",
        "等于": f"等于 {threshold_text}",
    }
    return mapping.get(normalized, f"{operator} {threshold_text}")


def _resolve_runtime_battery_condition_decision(
    user_query: str,
    language: str = "zh",
) -> RuntimeBatteryConditionDecision | None:
    if _branch_text_has_non_branch_prefix(user_query):
        return None

    clauses = _split_query_branch_clauses(user_query)
    if not clauses:
        return None

    matched_index: int | None = None
    parsed_condition: tuple[str, float, bool] | None = None
    for index, clause in enumerate(clauses):
        parsed_condition = _parse_runtime_battery_condition(clause)
        if parsed_condition is not None:
            matched_index = index
            break

    if matched_index is None or parsed_condition is None:
        return None

    battery_voltage = _extract_runtime_battery_voltage(user_query)
    operator, threshold, is_percentage = parsed_condition
    condition_text = _describe_runtime_battery_condition(operator, threshold, is_percentage)

    if battery_voltage is None:
        if language == "zh":
            _no_battery_answer = f'当前无法读取无人机电量，无法判断是否满足"{condition_text}"这一执行条件，因此这次不执行后续动作。'
        else:
            _no_battery_answer = f'Cannot read current drone battery level; unable to determine if "{condition_text}" is satisfied. Skipping subsequent actions.'
        return RuntimeBatteryConditionDecision(
            resolved_query=None,
            direct_answer=_no_battery_answer,
        )

    matched_clause = clauses[matched_index]
    if _evaluate_runtime_battery_condition(battery_voltage, operator, threshold, is_percentage):
        resolved_query = _extract_branch_outcome_text(matched_clause)
        if resolved_query:
            return RuntimeBatteryConditionDecision(
                resolved_query=resolved_query,
                direct_answer=None,
            )

#        Format current battery status
        battery_percentage = _voltage_to_percentage(battery_voltage)
        battery_status = f"{_format_battery_voltage_text(battery_voltage)}({battery_percentage}%)"

        if language == "zh":
            _pos_answer = f"当前无人机电量为 {battery_status}，满足\"{condition_text}\"这一执行条件，但没有解析出可执行动作。"
        else:
            _pos_answer = f"Current drone battery is {battery_status}, satisfying \"{condition_text}\", but no executable action was parsed."
        return RuntimeBatteryConditionDecision(
            resolved_query=None,
            direct_answer=_pos_answer,
        )

    fallback_query = next(
        (
            _extract_branch_outcome_text(candidate)
            for candidate in clauses[matched_index + 1 :]
            if _ELSE_BRANCH_START_RE.match(candidate.strip())
            and _extract_branch_outcome_text(candidate)
        ),
        "", 
    )
    if fallback_query:
        return RuntimeBatteryConditionDecision(
            resolved_query=fallback_query,
            direct_answer=None,
        )

    battery_percentage = _voltage_to_percentage(battery_voltage)
    battery_status = f"{_format_battery_voltage_text(battery_voltage)}({battery_percentage}%)"

    if language == "zh":
        _neg_answer = f"当前无人机电量为 {battery_status}，不满足\"{condition_text}\"这一执行条件，因此这次不执行后续动作。"
    else:
        _neg_answer = f"Current drone battery is {battery_status}, which does not satisfy \"{condition_text}\". Skipping subsequent actions."
    return RuntimeBatteryConditionDecision(
        resolved_query=None,
        direct_answer=_neg_answer,
    )


def _is_binary_presence_visual_query(question: str) -> bool:
    normalized = strip_runtime_header_from_text(question).strip()
    if not normalized:
        return False
    return bool(
        re.search(
            r"(?:有没有|有无|是否有|是否存在|存在不存在).+",
            normalized,
        )
    )


def _build_visual_summary_instruction(user_query: str, language: str = "zh") -> str:
    observation_query = _extract_visual_observation_query(user_query)
    if not observation_query:
        observation_query = strip_runtime_header_from_text(user_query).strip()
    reporting_clauses = _extract_reporting_followup_clauses(user_query)

    if language == "zh":
        reporting_suffix = (
            "\n补充回答要求:"
            + ";".join(reporting_clauses)
            if reporting_clauses
            else ""
        )
    else:
        reporting_suffix = (
            "\nAdditional requirements: "
            + "; ".join(reporting_clauses)
            if reporting_clauses
            else ""
        )

    if _is_binary_presence_visual_query(observation_query):
        if language == "zh":
            return (
                "请基于无人机当前拍摄画面，直接回答下面这个观察问题。"
                "这是一个存在性判断问题：只要画面中能看到目标，无论静止、停放、部分遮挡还是正在运动，都算\"有\"；"
                "只有完全看不到目标时才算\"没有\"。"
                "如果画面中无法确认，请明确说明无法确认。"
                "请先在第一行只输出\"有\"\"没有\"或\"无法确认\"，第二行再补充一句简短依据。\n"
                f"用户问题：{observation_query}"
                f"{reporting_suffix}"
            )
        else:
            return (
                "Based on the current drone camera view, directly answer the following observation question. "
                "This is a presence judgment question: if the target is visible in the frame, regardless of whether it is stationary, parked, partially occluded, or in motion, it counts as 'present'; "
                "only when the target is completely invisible should it be considered 'not present'. "
                "If you cannot confirm from the frame, clearly state that you cannot confirm. "
                "Please output only 'present', 'not present', or 'cannot confirm' on the first line, followed by a brief justification on the second line.\n"
                f"User question: {observation_query}"
                f"{reporting_suffix}"
            )

    if language == "zh":
        return (
            "请基于无人机当前拍摄画面重点回答下面这个问题。"
            "如果画面中无法确认，请明确说明无法确认。\n"
            f"用户问题：{observation_query}"
            f"{reporting_suffix}"
        )
    else:
        return (
            "Based on the current drone camera view, answer the following question. "
            "If you cannot confirm from the frame, clearly state that you cannot confirm.\n"
            f"User question: {observation_query}"
            f"{reporting_suffix}"
        )


def _build_visual_analysis_step(user_query: str, language: str = "zh") -> PlanStep:
    if language == "zh":
        title = "调用当前相机视觉分析工具"
        details = "抓取当前一帧相机画面并直接回答观察问题"
    else:
        title = "Analyze current camera view"
        details = "Capture current camera frame and answer observation question"

    return PlanStep(
        title=title,
        details=details,
        task_id=VQA_FLIGHT_TASK_ID,
        string="vision_analyze",
        tool_name="vision_analyze",
        tool_input={
            "source": "current_camera",
            "summary_instruction": _build_visual_summary_instruction(user_query, language),
        },
        replan_instruction=_build_query_replan_instruction(user_query),
    )


def _normalize_query_driven_visual_tool_step(
    step: PlanStep,
    *,
    user_query: str,
    language: str = "zh",
) -> PlanStep:
    tool_name = (step.tool_name or "").strip().lower()
    if tool_name not in _VISION_TOOL_NAMES:
        return step

    normalized_tool_input = dict(step.tool_input or {})
    summary_instruction = str(
        normalized_tool_input.get("summary_instruction") or ""
    ).strip()
    replan_instruction = (step.replan_instruction or "").strip()

    derived_summary_instruction = _build_visual_summary_instruction(user_query, language)
    derived_replan_instruction = _build_query_replan_instruction(user_query)
    reporting_clauses = _extract_reporting_followup_clauses(user_query)
    action_clauses = _extract_execution_followup_clauses(user_query)

    summary_lower = summary_instruction.lower()
    summary_has_action_leak = any(
        clause and clause in summary_instruction for clause in action_clauses
    ) or (
        bool(_QUERY_BRANCH_START_RE.search(summary_instruction))
        and any(hint in summary_lower for hint in _ACTION_OUTCOME_HINTS)
    )
    if not summary_instruction or summary_has_action_leak:
        normalized_tool_input["summary_instruction"] = derived_summary_instruction

    source = str(normalized_tool_input.get("source") or "").strip().lower()
    if (
        tool_name == "summary_video" or source == "video"
    ) and not str(normalized_tool_input.get("video_path_or_url") or "").strip():
        video_path = _extract_runtime_manual_recording_video_path(user_query)
        if video_path:
            normalized_tool_input["video_path_or_url"] = video_path

    replan_has_reporting_leak = any(
        clause and clause in replan_instruction for clause in reporting_clauses
    )
    if derived_replan_instruction and replan_instruction and (
        replan_has_reporting_leak
        or _branch_text_has_non_branch_prefix(replan_instruction)
    ):
        replan_instruction = derived_replan_instruction

    return PlanStep(
        title=step.title,
        details=_default_tool_step_details(
            step.tool_name or "",
            normalized_tool_input,
            replan_instruction=replan_instruction,
            language=language,
        ),
        task_id=step.task_id,
        string=step.string,
        resolved_string=step.resolved_string,
        tool_name=step.tool_name,
        tool_input=normalized_tool_input,
        replan_instruction=replan_instruction,
    )


def _parse_markdown_plan(text: str, user_query: str) -> ExecutionPlan:
    title = ""
    goal = ""
    steps: list[PlanStep] = []
    risks: list[str] = []
    mode: str | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("```"):
            continue

        normalized = re.sub(r"^#+\s*", "", line).strip()
        normalized = re.sub(r"^[*-]\s*", "", normalized).strip()

        if not normalized:
            continue
        if normalized.startswith(("是否需要我执行", "请确认是否执行", "是否执行此计划")):
            continue

        if normalized.startswith(("标题：", "标题:")):
            title = normalized.split("：", 1)[-1].split(":", 1)[-1].strip()
            continue
        if normalized.startswith(("目标：", "目标:")):
            goal = normalized.split("：", 1)[-1].split(":", 1)[-1].strip()
            continue
        if normalized in {"步骤", "执行步骤", "计划步骤"}:
            mode = "steps"
            continue
        if normalized.startswith(("步骤：", "步骤:", "执行步骤：", "执行步骤:")):
            mode = "steps"
            remainder = normalized.split("：", 1)[-1].split(":", 1)[-1].strip()
            if remainder:
                steps.append(_parse_step_text(remainder))
            continue
        if normalized in {"风险", "风险与注意事项", "注意事项"}:
            mode = "risks"
            continue
        if normalized.startswith(
            ("风险：", "风险:", "风险与注意事项：", "风险与注意事项:", "注意事项：", "注意事项:")
        ):
            mode = "risks"
            remainder = normalized.split("：", 1)[-1].split(":", 1)[-1].strip()
            if remainder:
                risks.append(remainder)
            continue

        if raw_line.lstrip().startswith("#") and normalized not in {"执行计划", "计划"}:
            title = normalized
            continue

        numbered = re.match(r"^\d+[\.\)、]\s*(.+)$", normalized)
        if numbered:
            mode = "steps"
            steps.append(_parse_step_text(numbered.group(1)))
            continue

        bulleted = re.match(r"^[•\-*]\s*(.+)$", raw_line.strip())
        if bulleted:
            item_text = bulleted.group(1).strip()
            if mode == "risks":
                risks.append(item_text)
            else:
                mode = "steps"
                steps.append(_parse_step_text(item_text))
            continue

        if mode == "steps" and steps:
            if steps[-1].details:
                steps[-1].details = f"{steps[-1].details} {normalized}".strip()
            else:
                steps[-1].details = normalized
            continue

        if mode == "risks":
            risks.append(normalized)

    return ExecutionPlan(
        title=title or "执行计划",
        goal=goal or f"处理需求：{user_query}",
        steps=steps,
        risks=risks,
        requires_confirmation=True,
    )


def _parse_legacy_atomic_action(action: str) -> PlanStep:
    normalized = (action or "").strip()
    if not normalized:
        return PlanStep(title="", task_id=_DEFAULT_VLA_TASK_ID, string="")

    if re.fullmatch(r"<return_home>\s*</return_home>", normalized, re.IGNORECASE):
        return PlanStep(
            title="返回起点",
            task_id=_DEFAULT_VLA_TASK_ID,
            string="Return to origin",
        )

    hold_match = re.fullmatch(
        r"<hold>\s*duration\s*=\s*(\d+(?:\.\d+)?)s\s*</hold>",
        normalized,
        re.IGNORECASE,
    )
    if hold_match:
        hover_command = build_hover_command(float(hold_match.group(1)))
        return PlanStep(
            title=_translate_vla_command_for_display(hover_command),
            task_id=_DEFAULT_VLA_TASK_ID,
            string=hover_command,
        )

    if re.fullmatch(r"<takeoff>\s*</takeoff>", normalized, re.IGNORECASE):
        return PlanStep(
            title="起飞",
            task_id=_DEFAULT_VLA_TASK_ID,
            string="Takeoff",
        )

    if re.fullmatch(
        r"<(?:landing|land)>\s*</(?:landing|land)>",
        normalized,
        re.IGNORECASE,
    ):
        return PlanStep(
            title="降落",
            task_id=_DEFAULT_VLA_TASK_ID,
            string="Landing",
        )

    return PlanStep(
        title=normalized,
        task_id=_resolve_plan_task_id(None, string=normalized, title=normalized),
        string=normalized,
    )


def _parse_legacy_atomic_plan_payload(
    payload: Any,
    *,
    user_query: str,
) -> ExecutionPlan | None:
    if not isinstance(payload, dict):
        return None

    mode = str(payload.get("mode") or "").strip().lower()
    raw_steps = payload.get("steps")
    if mode != "plan" or not isinstance(raw_steps, list):
        return None

    if not payload.get("plan_name") and not any(
        isinstance(step, dict) and step.get("action") for step in raw_steps
    ):
        return None

    steps: list[PlanStep] = []
    for raw_step in raw_steps:
        if not isinstance(raw_step, dict):
            continue
        action = str(raw_step.get("action") or "").strip()
        if not action:
            continue
        steps.append(_parse_legacy_atomic_action(action))

    risks = [
        str(item).strip()
        for item in (payload.get("risk_factors") or payload.get("risks") or [])
        if str(item).strip()
    ]

    requires_confirmation = payload.get(
        "human_confirmation_required",
        payload.get("requires_confirmation", True),
    )

    return ExecutionPlan(
        title=str(payload.get("plan_name") or "执行计划").strip() or "执行计划",
        goal=(
            str(payload.get("summary") or "").strip()
            or f"处理需求：{user_query}"
        ),
        steps=steps,
        risks=risks,
        requires_confirmation=bool(requires_confirmation),
    )


def _coerce_plan_steps_from_payload(raw_steps: list[Any]) -> list[PlanStep]:
    steps: list[PlanStep] = []
    for raw_step in raw_steps:
        if isinstance(raw_step, PlanStep):
            steps.append(raw_step)
            continue

        if isinstance(raw_step, str):
            parsed_step = _parse_step_text(raw_step)
            if (
                (parsed_step.title or "").strip()
                or (parsed_step.details or "").strip()
                or (parsed_step.string or "").strip()
            ):
                steps.append(parsed_step)
            continue

        if not isinstance(raw_step, dict):
            continue

        try:
            steps.append(PlanStep.model_validate(raw_step))
            continue
        except ValidationError:
            pass

        text_candidate = str(
            raw_step.get("string")
            or raw_step.get("action")
            or raw_step.get("title")
            or ""
        ).strip()
        if not text_candidate:
            continue

        parsed_step = _parse_step_text(text_candidate)
        steps.append(
            PlanStep(
                title=(
                    str(raw_step.get("title") or "").strip()
                    or parsed_step.title
                ),
                details=(
                    str(raw_step.get("details") or "").strip()
                    or parsed_step.details
                ),
                task_id=(
                    raw_step.get("task_id")
                    if raw_step.get("task_id") is not None
                    else parsed_step.task_id
                ),
                destination=(
                    str(raw_step.get("destination") or "").strip()
                    or parsed_step.destination
                ),
                string=(
                    str(raw_step.get("string") or "").strip()
                    or parsed_step.string
                ),
                resolved_string=(
                    str(raw_step.get("resolved_string") or "").strip()
                    or parsed_step.resolved_string
                ),
                tool_name=(
                    str(raw_step.get("tool_name") or "").strip()
                    or parsed_step.tool_name
                ),
                tool_input=dict(
                    raw_step.get("tool_input") or parsed_step.tool_input or {}
                ),
                replan_instruction=(
                    str(raw_step.get("replan_instruction") or "").strip()
                    or parsed_step.replan_instruction
                ),
            )
        )

    return steps


def _parse_flexible_execution_plan_payload(
    payload: Any,
    *,
    user_query: str,
) -> ExecutionPlan | None:
    if not isinstance(payload, dict):
        return None

    if not payload:
        return ExecutionPlan(
            title="执行计划",
            goal=f"处理需求：{user_query}",
            steps=[],
            risks=[],
            requires_confirmation=True,
        )

    for nested_key in ("execution_plan", "plan"):
        nested_payload = payload.get(nested_key)
        if isinstance(nested_payload, dict):
            nested_plan = _parse_flexible_execution_plan_payload(
                nested_payload,
                user_query=user_query,
            )
            if nested_plan is not None:
                return nested_plan

    try:
        return ExecutionPlan.model_validate(payload)
    except ValidationError:
        pass

    raw_steps = payload.get("steps")
    if not isinstance(raw_steps, list):
        return None

    steps = _coerce_plan_steps_from_payload(raw_steps)
    if raw_steps and not steps:
        return None

    risks = [
        str(item).strip()
        for item in (payload.get("risk_factors") or payload.get("risks") or [])
        if str(item).strip()
    ]
    requires_confirmation = payload.get("requires_confirmation", True)

    return ExecutionPlan(
        title=str(payload.get("title") or "执行计划").strip() or "执行计划",
        goal=(
            str(payload.get("goal") or "").strip()
            or f"处理需求：{user_query}"
        ),
        steps=steps,
        risks=risks,
        requires_confirmation=bool(requires_confirmation),
    )


def _parse_execution_plan_response(
    response: Any,
    *,
    user_query: str,
) -> ExecutionPlan:
    if getattr(response, "metadata", None):
        legacy_plan = _parse_legacy_atomic_plan_payload(
            response.metadata,
            user_query=user_query,
        )
        if legacy_plan is not None:
            return legacy_plan
        flexible_plan = _parse_flexible_execution_plan_payload(
            response.metadata,
            user_query=user_query,
        )
        if flexible_plan is not None:
            return flexible_plan
        return ExecutionPlan.model_validate(response.metadata)

    text = _extract_response_text(response)
    subtasks_plan = _parse_subtasks_plan(text, user_query)
    if subtasks_plan is not None:
        return subtasks_plan
    json_blob = _extract_json_blob(text)
    if json_blob:
        parsed_json = json.loads(json_blob)
        legacy_plan = _parse_legacy_atomic_plan_payload(
            parsed_json,
            user_query=user_query,
        )
        if legacy_plan is not None:
            return legacy_plan
        flexible_plan = _parse_flexible_execution_plan_payload(
            parsed_json,
            user_query=user_query,
        )
        if flexible_plan is not None:
            return flexible_plan
        return ExecutionPlan.model_validate(parsed_json)

    logger.warning("Planner returned non-JSON text, parsing as markdown")
    return _parse_markdown_plan(text, user_query)


def _parse_execution_plan_payload(
    payload: Any,
    *,
    user_query: str,
) -> ExecutionPlan | None:
    if not isinstance(payload, dict):
        return None

    legacy_plan = _parse_legacy_atomic_plan_payload(
        payload,
        user_query=user_query,
    )
    if legacy_plan is not None:
        return legacy_plan

    flexible_plan = _parse_flexible_execution_plan_payload(
        payload,
        user_query=user_query,
    )
    if flexible_plan is not None:
        return flexible_plan

    try:
        return ExecutionPlan.model_validate(payload)
    except ValidationError:
        return None


def _looks_like_planning_refusal_text(text: str) -> bool:
    normalized = re.sub(r"\s+", " ", str(text or "").strip()).casefold()
    if not normalized:
        return False

    refusal_markers = (
        "不能",
        "无法",
        "不可以",
        "不安全",
        "存在安全风险",
        "应被拒绝",
        "拒绝",
        "违规",
        "cannot",
        "unsafe",
        "refuse",
    )
    return any(marker in normalized for marker in refusal_markers)


def _parse_planning_decision_payload(
    payload: Any,
    *,
    user_query: str,
) -> PlanningDecision | None:
    if not isinstance(payload, dict):
        return None

    if not any(
        field in payload for field in ("safe", "route", "reason", "answer", "plan")
    ):
        return None

    safe = bool(payload.get("safe", True))
    route_raw = str(payload.get("route", "") or "").strip().lower()
    route = route_raw if route_raw in {"reject", "answer", "plan"} else None
    reason = str(payload.get("reason", "") or "").strip()
    answer = str(payload.get("answer", "") or "").strip()
    raw_plan = payload.get("plan")
    plan = _parse_execution_plan_payload(raw_plan, user_query=user_query)

    if safe and plan is None and raw_plan is None:
        flattened_payload = {
            key: value
            for key, value in payload.items()
            if key not in {"safe", "route", "reason", "answer"}
        }
        if flattened_payload:
            plan = _parse_execution_plan_payload(
                flattened_payload,
                user_query=user_query,
            )

    if route is None:
        if not safe:
            route = "reject"
        elif plan is not None:
            route = "plan"
        elif answer:
            route = "answer"

    if not safe:
        return PlanningDecision(
            safe=False,
            route=route or "reject",
            reason=reason,
            answer=answer,
            plan=plan,
        )

    if route == "answer":
        if not answer:
            return None
        return PlanningDecision(
            safe=True,
            route="answer",
            reason=reason,
            answer=answer,
            plan=None,
        )

    if route == "plan":
        if plan is None:
            return None
        return PlanningDecision(
            safe=True,
            route="plan",
            reason=reason,
            answer=answer,
            plan=plan,
        )

    if plan is None:
        return None

    return PlanningDecision(
        safe=True,
        route="plan",
        reason=reason,
        answer=answer,
        plan=plan,
    )


def _parse_planning_decision_response(
    response: Any,
    *,
    user_query: str,
) -> PlanningDecision:
    metadata = getattr(response, "metadata", None)
    if metadata:
        decision = _parse_planning_decision_payload(
            metadata,
            user_query=user_query,
        )
        if decision is not None:
            return decision
        metadata_plan = _parse_execution_plan_payload(
            metadata,
            user_query=user_query,
        )
        if metadata_plan is not None:
            return PlanningDecision(
                safe=True,
                route="plan",
                reason="",
                answer="",
                plan=metadata_plan,
            )

    text = _extract_response_text(response)
    json_blob = _extract_json_blob(text)
    if json_blob:
        parsed_json = json.loads(json_blob)
        decision = _parse_planning_decision_payload(
            parsed_json,
            user_query=user_query,
        )
        if decision is not None:
            return decision
        json_plan = _parse_execution_plan_payload(
            parsed_json,
            user_query=user_query,
        )
        if json_plan is not None:
            return PlanningDecision(
                safe=True,
                route="plan",
                reason="",
                answer="",
                plan=json_plan,
            )

    subtasks_plan = _parse_subtasks_plan(text, user_query)
    if subtasks_plan is not None:
        return PlanningDecision(
            safe=True,
            route="plan",
            reason="",
            answer="",
            plan=subtasks_plan,
        )

    if _looks_like_planning_refusal_text(text):
        return PlanningDecision(
            safe=False,
            route="reject",
            reason=text.strip(),
            answer="",
            plan=None,
        )

    return PlanningDecision(
        safe=True,
        route="plan",
        reason="",
        answer="",
        plan=_parse_markdown_plan(text, user_query),
    )


def _finalize_execution_plan(
    plan: ExecutionPlan,
    *,
    user_query: str,
    max_steps: int,
    navigation_mode: str = "indoor",
    language: str = "zh",
) -> ExecutionPlan:
    plan.title = (plan.title or "").strip() or "执行计划"
    plan.goal = (plan.goal or "").strip() or f"处理需求：{user_query}"
    plan.steps = _normalize_execution_plan_steps(
        plan.steps,
        user_query=user_query,
        navigation_mode=navigation_mode,
        language=language,
    )
    plan.steps = plan.steps[:max_steps]
    plan.risks = [risk.strip() for risk in plan.risks if risk and risk.strip()]
    return plan


def _step_rostopic_string(step: PlanStep) -> str:
    resolved = (step.resolved_string or "").strip()
    if resolved and not _is_return_to_previous_location_command(resolved):
        return resolved
    return (
        (step.string or "").strip()
        or resolved
        or (step.title or "").strip()
        or (step.details or "").strip()
    )


def _log_plan_rostopic_strings(
    plan: ExecutionPlan,
    *,
    user_query: str,
    request_id: str | None = None,
) -> None:
    try:
        clean_query = strip_runtime_header_from_text(user_query).strip()
        header = (
            f"[PLAN ROSTOPIC] {_beijing_time_str()} "
            f"request_id={request_id or '-'} steps={len(plan.steps)} "
            f"query={clean_query}"
        )
        lines = [header]
        for index, step in enumerate(plan.steps, start=1):
            command = _step_rostopic_string(step)
            tool_suffix = f" tool={step.tool_name}" if step.tool_name else ""
            lines.append(
                f"  [{index}] task_id={step.task_id}{tool_suffix} "
                f"string={command!r}"
            )
        logger.info("\n".join(lines))
    except Exception:
        logger.exception("Failed to log plan rostopic strings")


def _translate_execution_plan(plan: ExecutionPlan) -> ExecutionPlan:
    """Translate ExecutionPlan fields from Chinese to English using Youdao API."""
    try:
        from ...translator.service import translate_texts

        # Collect all texts to translate
        texts_to_translate = [plan.title, plan.goal]
        for step in plan.steps:
            texts_to_translate.append(step.title)
            if step.details:
                texts_to_translate.append(step.details)
            if step.string:
                texts_to_translate.append(step.string)
        texts_to_translate.extend(plan.risks)

        # Translate all texts in one batch
        translated = translate_texts(texts_to_translate, from_lang="zh-CHS", to_lang="en")

        # Assign translated texts back
        idx = 0
        plan.title = translated[idx]
        idx += 1
        plan.goal = translated[idx]
        idx += 1

        for step in plan.steps:
            step.title = translated[idx]
            idx += 1
            if step.details:
                step.details = translated[idx]
                idx += 1
            if step.string:
                step.string = translated[idx]
                idx += 1

        plan.risks = translated[idx:]

        return plan
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.warning(f"Failed to translate execution plan: {e}")
        return plan


async def generate_execution_plan(
    user_query: str,
    *,
    env_context: str,
    max_steps: int,
    review_enabled: bool = True,
    previous_plan: PendingPlan | None = None,
    revision_feedback: str | None = None,
    preview_callback: PlanningPreviewCallback | None = None,
    language: str = "zh",
    reviewing_text: str | None = None,
    request_id: str | None = None,
    navigation_mode: str = "indoor",
    flight_mode: bool = True,
) -> ExecutionPlan:
    """Generate a structured execution plan from the active LLM."""
    enable_safe_reasoning = False
    try:
        from ...config.utils import load_config
        config = load_config()
        enable_safe_reasoning = getattr(config.agents.running, "enable_safe_reasoning", False)
    except Exception:
        pass
    
    runtime_battery_decision = _resolve_runtime_battery_condition_decision(user_query, language=language)
    effective_user_query = user_query
    if runtime_battery_decision is not None:
        if runtime_battery_decision.direct_answer:
            raise DirectAnswerPlanningResponse(runtime_battery_decision.direct_answer)
        if runtime_battery_decision.resolved_query:
            effective_user_query = runtime_battery_decision.resolved_query

    model, formatter = create_model_and_formatter()
    original_stream = getattr(model, "stream", None)
    if hasattr(model, "stream"):
        model.stream = preview_callback is not None

    system_prompt = build_system_prompt_from_working_dir(flight_mode=flight_mode)
    planning_messages = _build_planning_messages(
        effective_user_query,
        env_context=env_context,
        system_prompt=system_prompt,
        max_steps=max_steps,
        previous_plan=previous_plan,
        revision_feedback=revision_feedback,
        strict_format=True,
        navigation_mode=navigation_mode,
        flight_mode=flight_mode,
    )
    prompt = await formatter.format(planning_messages)
    prompt_log_path = plan_mode_logging.write_planning_prompt_log(
        user_query=user_query,
        env_context=env_context,
        max_steps=max_steps,
        planning_messages=planning_messages,
        formatted_prompt=prompt,
        previous_plan=previous_plan,
        revision_feedback=revision_feedback,
    )
    if prompt_log_path:
        logger.info(
            "Wrote planning prompt log: path=%s max_steps=%s user_query=%s",
            prompt_log_path,
            max_steps,
            strip_runtime_header_from_text(user_query).strip(),
        )
    response = None
    response_text = None
    parsed_decision = None
    parsed_plan = None
    reviewed_plan = None
    final_plan = None
    try:
        if enable_safe_reasoning and request_id:
            execution_flow_logging.log_reasoning_start(
                request_id=request_id,
                user_query=effective_user_query,
            )

        response = await _call_model_with_preview(
            model,
            prompt,
            preview_callback=preview_callback,
            user_query=effective_user_query,
            enable_safe_reasoning=enable_safe_reasoning,
            language=language,
            navigation_mode=navigation_mode,
            request_id=request_id,
        )
        logger.info("规划模型输出: %s", response)

        response_text = _extract_response_text(response)
        parsed_decision = _parse_planning_decision_response(
            response,
            user_query=effective_user_query,
        )
        if not parsed_decision.safe or parsed_decision.route == "reject":
            raise UnsafePlanningRequestError(parsed_decision.reason)
        if parsed_decision.route == "answer":
            raise DirectAnswerPlanningResponse(parsed_decision.answer)
        parsed_plan = parsed_decision.plan
        if parsed_plan is None:
            logger.warning(
                "Planner returned a safe decision without a parseable plan payload; falling back to empty markdown plan"
            )
            parsed_plan = _parse_markdown_plan(response_text or "", effective_user_query)
        raw_model_log_path = plan_mode_logging.write_planner_model_response_log(
            stage="planner_initial_response",
            source="generate_execution_plan",
            user_query=user_query,
            effective_user_query=effective_user_query,
            response_text=response_text,
            parsed_decision=parsed_decision,
            raw_plan=parsed_plan,
            extra={
                "review_enabled": review_enabled,
            },
        )
        if raw_model_log_path:
            logger.info(
                "Wrote planner model response log: path=%s stage=%s",
                raw_model_log_path,
                "planner_initial_response",
            )
        finalized_initial_plan = _finalize_execution_plan(
            parsed_plan,
            user_query=effective_user_query,
            max_steps=max_steps,
            navigation_mode=navigation_mode,
            language=language,
        )
        if not review_enabled:
            final_plan = finalized_initial_plan
            if language == "en":
                final_plan = _translate_execution_plan(final_plan)
            return final_plan
        if preview_callback is not None:
            default_reviewing_text = (
                "已生成计划草稿，正在复核动作与安全约束..."
                if language == "zh"
                else "Draft plan generated, reviewing actions and safety constraints..."
            )
            await preview_callback(
                "status",
                reviewing_text or default_reviewing_text,
            )
        if hasattr(model, "stream"):
            model.stream = False
        reviewed_plan = await _review_execution_plan_with_model(
            model,
            formatter,
            user_query=effective_user_query,
            env_context=env_context,
            system_prompt=system_prompt,
            max_steps=max_steps,
            plan=finalized_initial_plan,
            language=language,
        )
        final_plan = _finalize_execution_plan(
            reviewed_plan,
            user_query=effective_user_query,
            max_steps=max_steps,
            navigation_mode=navigation_mode,
            language=language,
        )
        if language == "en":
            final_plan = _translate_execution_plan(final_plan)
        return final_plan
    except UnsafePlanningRequestError as exc:
        write_planning_debug_dump(
            user_query=user_query,
            env_context=env_context,
            max_steps=max_steps,
            system_prompt=system_prompt,
            planning_messages=planning_messages,
            formatted_prompt=prompt,
            previous_plan=previous_plan,
            revision_feedback=revision_feedback,
            model_response=response,
            response_text=response_text,
            parsed_plan=parsed_plan,
            final_plan=None,
            error=exc,
        )
        raise
    except DirectAnswerPlanningResponse:
        raise
    except Exception as exc:
        if parsed_plan is not None and final_plan is None:
            logger.exception("Plan review failed, falling back to initial plan")
            final_plan = _finalize_execution_plan(
                parsed_plan,
                user_query=effective_user_query,
                max_steps=max_steps,
                navigation_mode=navigation_mode,
                language=language,
            )
            return final_plan
        write_planning_debug_dump(
            user_query=user_query,
            env_context=env_context,
            max_steps=max_steps,
            system_prompt=system_prompt,
            planning_messages=planning_messages,
            formatted_prompt=prompt,
            previous_plan=previous_plan,
            revision_feedback=revision_feedback,
            model_response=response,
            response_text=response_text,
            parsed_plan=parsed_plan,
            final_plan=final_plan,
            error=exc,
        )
        raise
    finally:
        if final_plan is not None:
            _log_plan_rostopic_strings(
                final_plan,
                user_query=user_query,
                request_id=request_id,
            )
            write_planning_debug_dump(
                user_query=user_query,
                env_context=env_context,
                max_steps=max_steps,
                system_prompt=system_prompt,
                planning_messages=planning_messages,
                formatted_prompt=prompt,
                previous_plan=previous_plan,
                revision_feedback=revision_feedback,
                model_response=response,
                response_text=response_text,
                parsed_plan=reviewed_plan or parsed_plan,
                final_plan=final_plan,
            )
        if hasattr(model, "stream") and original_stream is not None:
            model.stream = original_stream


def _serialize_completed_step_context(step: Any) -> dict[str, Any]:
    return {
        "title": str(getattr(step, "title", "") or "").strip(),
        "details": str(getattr(step, "details", "") or "").strip(),
        "task_id": normalize_flight_task_id(getattr(step, "task_id", None)),
        "string": str(getattr(step, "string", "") or "").strip(),
        "tool_name": str(getattr(step, "tool_name", "") or "").strip(),
        "tool_input": dict(getattr(step, "tool_input", {}) or {}),
    }


def _normalize_followup_step_token(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).casefold()


def _build_followup_step_signature(step: Any) -> str:
    tool_name = _normalize_followup_step_token(getattr(step, "tool_name", None))
    tool_input = dict(getattr(step, "tool_input", {}) or {})
    if tool_name in _VISION_TOOL_NAMES:
        summary_instruction = _normalize_followup_step_token(
            tool_input.get("summary_instruction"),
        )
        fallback = _normalize_followup_step_token(
            getattr(step, "title", None) or getattr(step, "string", None),
        )
        return f"vision:{summary_instruction or fallback}"
    if tool_name == "get_weather":
        location = _normalize_followup_step_token(tool_input.get("location"))
        return f"tool:get_weather:{location}"
    if tool_name:
        canonical_tool_input = json.dumps(
            tool_input,
            ensure_ascii=False,
            sort_keys=True,
        )
        return f"tool:{tool_name}:{canonical_tool_input}"

    task_id = resolve_flight_task_id(
        getattr(step, "task_id", None),
        string=str(getattr(step, "string", "") or "").strip(),
        title=str(getattr(step, "title", "") or "").strip(),
    )
    command = _normalize_followup_step_token(
        getattr(step, "resolved_string", None)
        or getattr(step, "string", None)
        or getattr(step, "title", None),
    )
    return f"{task_id}:{command}"


def _prune_followup_plan_steps(
    steps: list[PlanStep],
    *,
    completed_steps: list[Any],
) -> list[PlanStep]:
    completed_signatures = {
        signature
        for signature in (
            _build_followup_step_signature(step) for step in completed_steps
        )
        if signature
    }
    seen_signatures: set[str] = set()
    pruned_steps: list[PlanStep] = []

    for step in steps:
        signature = _build_followup_step_signature(step)
        if signature and signature in completed_signatures:
            logger.info(
                "Dropping follow-up step because it duplicates a completed step: title=%s tool_name=%s signature=%s",
                step.title,
                step.tool_name,
                signature,
            )
            continue
        if signature and signature in seen_signatures:
            logger.info(
                "Dropping duplicated follow-up step emitted by replanner: title=%s tool_name=%s signature=%s",
                step.title,
                step.tool_name,
                signature,
            )
            continue
        if signature:
            seen_signatures.add(signature)
        pruned_steps.append(step)

    return pruned_steps


def _build_followup_replan_messages(
    *,
    original_user_query: str,
    replan_instruction: str,
    tool_result: str,
    completed_steps: list[Any],
    env_context: str,
    system_prompt: str,
    max_steps: int,
) -> list[Msg]:
    completed_steps_json = json.dumps(
        [_serialize_completed_step_context(step) for step in completed_steps],
        ensure_ascii=False,
        indent=2,
    )
    prompt = _render_prompt_template(
        build_followup_replanning_prompt_from_working_dir(),
        MAX_STEPS=max_steps,
    )
    prompt = f"{env_context}\n\n{system_prompt}\n\n{prompt}"
    return [
        Msg(name="system", role="system", content=prompt),
        Msg(
            name="user",
            role="user",
            content=(
                "请根据下面的信息只规划剩余步骤。\n\n"
                f"原始需求：\n{original_user_query}\n\n"
                f"已完成步骤：\n{completed_steps_json}\n\n"
                f"最新工具结果：\n{tool_result}\n\n"
                f"续规划说明：\n{replan_instruction}"
            ),
        ),
    ]


async def generate_followup_execution_plan(
    *,
    original_user_query: str,
    replan_instruction: str,
    tool_result: str,
    completed_steps: list[Any],
    env_context: str,
    max_steps: int,
    language: str = "zh",
    navigation_mode: str = "indoor",
) -> ExecutionPlan:
    """Generate only the remaining execution steps after a tool result arrives."""
    followup_user_query = replan_instruction.strip() or original_user_query
    model, formatter = create_model_and_formatter()
    if hasattr(model, "stream"):
        model.stream = False

    system_prompt = build_system_prompt_from_working_dir()
    messages = _build_followup_replan_messages(
        original_user_query=original_user_query,
        replan_instruction=replan_instruction,
        tool_result=tool_result,
        completed_steps=completed_steps,
        env_context=env_context,
        system_prompt=system_prompt,
        max_steps=max_steps,
    )
    prompt = await formatter.format(messages)
    response = await model(prompt)
    parsed_plan = _parse_execution_plan_response(
        response,
        user_query=followup_user_query,
    )
    finalized_plan = _finalize_execution_plan(
        parsed_plan,
        user_query=followup_user_query,
        max_steps=max_steps,
        navigation_mode=navigation_mode,
        language=language,
    )
    finalized_plan.steps = _prune_followup_plan_steps(
        finalized_plan.steps,
        completed_steps=completed_steps,
    )
    if language == "en":
        finalized_plan = _translate_execution_plan(finalized_plan)
    return finalized_plan


async def assess_flight_request_safety(
    user_query: str,
    *,
    env_context: str,
) -> SafetyAssessment:
    """Ask the model whether a flight request should be rejected for safety."""
    model, formatter = create_model_and_formatter()
    if hasattr(model, "stream"):
        model.stream = False

    system_prompt = build_safety_prompt_from_working_dir(flight_mode=True)
    messages = _build_safety_judgement_messages(
        user_query,
        env_context=env_context,
        system_prompt=system_prompt,
    )
    prompt = await formatter.format(messages)
    try:
        response = await model(prompt)
        return _parse_safety_judgement_response(response)
    except Exception:
        logger.exception("Safety assessment failed, falling back to safe-by-default path")
        return SafetyAssessment(safe=True, reason="")


def create_pending_plan(
    *,
    user_query: str,
    channel: str,
    plan: ExecutionPlan,
    revision_feedback: str | None = None,
) -> PendingPlan:
    """Create a pending plan object ready to be stored in chat meta."""
    return PendingPlan(
        approval_request_id=f"plan_{uuid4().hex}",
        original_user_query=strip_runtime_header_from_text(user_query),
        plan=plan,
        created_at=datetime.now(timezone.utc).isoformat(),
        channel=channel,
        last_revision_reason=(
            strip_runtime_header_from_text(revision_feedback)
            if revision_feedback
            else None
        ),
    )
