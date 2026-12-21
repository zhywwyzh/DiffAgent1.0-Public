# -*- coding: utf-8 -*-
"""Minimal fallback for navigation-keyword scene-graph plans."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Sequence

from ...flight.models import (
    MAP_SEARCH_FLIGHT_TASK_ID,
    OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
    INDOOR_NAVIGATION_FLIGHT_TASK_ID,
)
from .ephemeral_context import strip_runtime_header_from_text

_NAVIGATION_TOOL_NAMES = frozenset(
    {"amap_navigation", "search_map", "map_navigation"}
)
_CLAUSE_SPLIT_RE = re.compile(
    r"(?:，|。|！|？|!|\?|；|;|然后|再|并且|并|同时|之后|以后|\s+and\s+|\s+then\s+)"
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

_LEADING_SCOPE_PATTERNS = (
    re.compile(
        r"^(?:在)?\s*"
        r"(?:\d+(?:\.\d+)?\s*(?:公里|千米|km|米|m)\s*(?:范围内|内|以内)\s*)?"
        r"(?:最近的?|附近的?|周边的?|周围的?)?\s*"
        r"(?:一家|一个|一间|一处|一座|一栋)?\s*",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:范围内|附近|周边|周围)\s*(?:最近的?)?\s*(?:一家|一个|一间|一处|一座|一栋)?\s*",
        re.IGNORECASE,
    ),
)
_MAX_DISTANCE_PATTERNS = (
    re.compile(
        r"(?:周围|附近|周边|范围|半径)\s*"
        r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>公里|千米|km|米|m)(?:内|以内)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>公里|千米|km|米|m)(?:范围内|内|以内)",
        re.IGNORECASE,
    ),
)
_NAVIGATION_QUERY_PATTERNS = (
    # 中文模式
    re.compile(
        r"(?:^|[，。！？!?；;\s])"
        r"(?:请|帮我|帮忙|麻烦|然后请|然后|再|继续|直接|先)?\s*"
        r"(?:通过\s*)?(?:gps\s*)?导航(?:到|至|去)\s*(?P<target>[^，。！？!?；;]+)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:^|[，。！？!?；;\s])"
        r"(?:请|帮我|帮忙|麻烦|然后请|然后|再|继续|直接|先)?\s*"
        r"(?:通过\s*)?gps\s*导航\s*(?P<target>[^，。！？!?；;]+)",
        re.IGNORECASE,
    ),
    # 英文模式 
    re.compile(
        r"(?:^|[,\.!?;:\s])"
        r"(?:please\s+|help\s+me\s+|could\s+you\s+|can\s+you\s+)?"
        r"(?:navigate\s+to|navigate)\s+"
        r"(?:the\s+)?(?P<target>[^,\.!?;:]+)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:^|[,\.!?;:\s])"
        r"(?:please\s+|help\s+me\s+|could\s+you\s+|can\s+you\s+)?"
        r"(?:gps\s+)?navigation\s+to\s+"
        r"(?:the\s+)?(?P<target>[^,\.!?;:]+)",
        re.IGNORECASE,
    ),
)
_RETURN_STEP_RE = re.compile(
    r"^(?:return(?: to)?|返回|回到|返航|原路返回)", re.IGNORECASE
)
_TARGETING_PREFIXES_EN = (
    "reach ",
    "navigate to ",
    "smart navigation to ",
    "fly to ",
    "go to ",
    "move to ",
)
_TARGETING_PREFIXES_ZH = (
    "飞到",
    "前往",
    "飞往",
    "去往",
    "去到",
    "到达",
    "靠近",
    "接近",
    "导航到",
    "导航至",
    "gps导航",
    "智能导航",
)


@dataclass(frozen=True)
class _NavigationIntent:
    destination: str
    max_distance_m: float | None
    prefer_chinese: bool


def ensure_scene_graph_navigation_chain(
    steps: Sequence[Any],
    *,
    user_query: str,
    build_step: Callable[..., Any],
) -> list[Any]:
    """Rewrite a single generic navigation main step into the 6 -> 7 chain."""
    intent = _extract_navigation_intent(user_query)
    normalized_steps = list(steps)
    if intent is None or _contains_structured_navigation_step(normalized_steps):
        return normalized_steps

    main_index = _find_navigation_main_step_index(
        normalized_steps,
        destination=intent.destination,
    )
    if main_index is None:
        return normalized_steps

    normalized_steps[main_index] = _build_smart_navigation_step(
        intent,
        build_step=build_step,
        source_step=normalized_steps[main_index],
    )
    normalized_steps.insert(
        main_index,
        _build_map_search_step(intent, build_step=build_step),
    )
    return normalized_steps


def _extract_navigation_intent(user_query: str) -> _NavigationIntent | None:
    clean_query = strip_runtime_header_from_text(user_query).strip()
    if not clean_query:
        return None

    raw_target = ""
    for pattern in _NAVIGATION_QUERY_PATTERNS:
        match = pattern.search(clean_query)
        if match:
            raw_target = str(match.group("target") or "").strip()
            break
    if not raw_target:
        return None

    max_distance_m = _extract_query_max_distance_m(clean_query)
    destination = _normalize_destination(raw_target, max_distance_m=max_distance_m)
    if not destination:
        return None

    return _NavigationIntent(
        destination=destination,
        max_distance_m=max_distance_m,
        prefer_chinese=_contains_cjk(clean_query),
    )


def _contains_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text or ""))


def _extract_query_max_distance_m(text: str) -> float | None:
    for pattern in _MAX_DISTANCE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        try:
            value = float(match.group("num"))
        except (TypeError, ValueError):
            continue
        unit = str(match.group("unit") or "").lower()
        if unit in {"公里", "千米", "km"}:
            return value * 1000.0
        return value
    return None


def _normalize_destination(
    raw_target: str,
    *,
    max_distance_m: float | None,
) -> str:
    destination = _CLAUSE_SPLIT_RE.split(raw_target, maxsplit=1)[0].strip()
    destination = destination.strip("“”\"'` ")
    destination = re.sub(r"^(?:到|至|去)\s*", "", destination, flags=re.IGNORECASE)

    for pattern in _LEADING_SCOPE_PATTERNS:
        destination = pattern.sub("", destination).strip()

    if max_distance_m is not None:
        destination = re.sub(
            r"^\d+(?:\.\d+)?\s*(?:公里|千米|km|米|m)\s*(?:范围内|内|以内)?\s*",
            "",
            destination,
            flags=re.IGNORECASE,
        ).strip()

    destination = destination.lstrip("的 ")
    return destination


def _step_task_id(step: Any) -> int:
    try:
        return int(getattr(step, "task_id", 0))
    except (TypeError, ValueError):
        return 0


def _step_tool_name(step: Any) -> str:
    return str(getattr(step, "tool_name", "") or "").strip()


def _step_tool_name_lower(step: Any) -> str:
    return _step_tool_name(step).lower()


def _step_texts(step: Any) -> tuple[str, str, str]:
    return (
        str(getattr(step, "title", "") or "").strip(),
        str(getattr(step, "string", "") or "").strip(),
        str(getattr(step, "details", "") or "").strip(),
    )


def _contains_structured_navigation_step(steps: Sequence[Any]) -> bool:
    for step in steps:
        if _step_task_id(step) in {
            MAP_SEARCH_FLIGHT_TASK_ID,
            OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
            INDOOR_NAVIGATION_FLIGHT_TASK_ID,
        }:
            return True
        if _step_tool_name_lower(step) in _NAVIGATION_TOOL_NAMES:
            return True
    return False


def _normalize_match_text(text: str) -> str:
    normalized = re.sub(r"\s+", "", str(text or "").strip()).lower()
    normalized = normalized.replace("的", "")
    return normalized


def _step_mentions_destination(step: Any, destination: str) -> bool:
    destination_key = _normalize_match_text(destination)
    if not destination_key:
        return False
    return any(
        destination_key in _normalize_match_text(text)
        for text in _step_texts(step)
        if text
    )


def _is_return_step(step: Any) -> bool:
    return any(
        _RETURN_STEP_RE.match(text)
        for text in _step_texts(step)
        if text
    )


def _is_navigation_like_main_step(step: Any) -> bool:
    if _step_tool_name(step):
        return False
    if _step_task_id(step) in {
        MAP_SEARCH_FLIGHT_TASK_ID,
        OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
        INDOOR_NAVIGATION_FLIGHT_TASK_ID,
    }:
        return False
    if _is_return_step(step):
        return False

    texts = _step_texts(step)
    lowered = [text.lower() for text in texts if text]
    return any(
        text.startswith(prefix)
        for text in lowered
        for prefix in _TARGETING_PREFIXES_EN
    ) or any(
        text.startswith(prefix)
        for text in texts
        for prefix in _TARGETING_PREFIXES_ZH
    )


def _find_navigation_main_step_index(
    steps: Sequence[Any],
    *,
    destination: str,
) -> int | None:
    destination_matches: list[int] = []
    fallback_matches: list[int] = []
    for index, step in enumerate(steps):
        if not _is_navigation_like_main_step(step):
            continue
        if _step_mentions_destination(step, destination):
            destination_matches.append(index)
        else:
            fallback_matches.append(index)

    if destination_matches:
        return destination_matches[0]
    if fallback_matches:
        return fallback_matches[0]
    return None


def _format_distance_text(distance_m: float) -> str:
    if float(distance_m).is_integer():
        return f"{int(distance_m)}米"
    return f"{distance_m:g}米"


def _build_map_search_step(
    intent: _NavigationIntent,
    *,
    build_step: Callable[..., Any],
) -> Any:
    tool_input: dict[str, Any] = {"destination": intent.destination}
    if intent.max_distance_m is not None:
        tool_input["max_distance"] = intent.max_distance_m

    if intent.prefer_chinese:
        title = f"地图搜索{intent.destination}位置"
        string = title
        if intent.max_distance_m is not None:
            string = (
                f"在{_format_distance_text(intent.max_distance_m)}内地图搜索"
                f"{intent.destination}位置"
            )
    else:
        title = f"Map search for {intent.destination}"
        string = title
        if intent.max_distance_m is not None:
            string = (
                f"Map search for {intent.destination} "
                f"within {intent.max_distance_m:g} meters"
            )

    return build_step(
        title=title,
        details="",
        task_id=MAP_SEARCH_FLIGHT_TASK_ID,
        string=string,
        resolved_string="",
        tool_name=None,
        tool_input=tool_input,
        replan_instruction="",
    )


def _build_smart_navigation_step(
    intent: _NavigationIntent,
    *,
    build_step: Callable[..., Any],
    source_step: Any | None = None,
) -> Any:
    details = str(getattr(source_step, "details", "") or "").strip()
    resolved_string = str(
        getattr(source_step, "resolved_string", "") or ""
    ).strip()
    replan_instruction = str(
        getattr(source_step, "replan_instruction", "") or ""
    ).strip()

    # 始终使用中文标题，因为destination已经是从用户输入中提取的原始语言
    title = f"智能导航到{intent.destination}"
    string = title

    return build_step(
        title=title,
        details=details,
        task_id=INDOOR_NAVIGATION_FLIGHT_TASK_ID,
        string=string,
        resolved_string=resolved_string,
        tool_name=None,
        tool_input={},
        replan_instruction=replan_instruction,
    )
