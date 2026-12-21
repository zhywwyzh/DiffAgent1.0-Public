# -*- coding: utf-8 -*-
"""Amap navigation tool: geocode destination and return route/points."""

from __future__ import annotations

import asyncio
import ast
import json
import logging
import math
import os
import re
from typing import Any

import requests
from agentscope.message import TextBlock
from agentscope.tool import ToolResponse

from ...config import load_config

logger = logging.getLogger(__name__)

_DEFAULT_STRATEGY = 0
_DEFAULT_MAX_POINTS = 200


def _text_response(text: str) -> ToolResponse:
    return ToolResponse(content=[TextBlock(type="text", text=text)])


def _parse_distance_value(value: Any) -> float | None:
    """Parse distance input into meters."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().lower()
    if not text:
        return None
    match = re.search(r"(-?\d+(?:\.\d+)?)", text)
    if not match:
        return None
    number = float(match.group(1))
    if "公里" in text or "千米" in text or "km" in text:
        return number * 1000.0
    if "厘米" in text or "cm" in text:
        return number / 100.0
    return number


def _get_amap_key() -> str:
    key = os.getenv("AMAP_KEY", "").strip()
    if key:
        return key

    cfg = load_config()
    tools_cfg = getattr(cfg, "tools", None)
    if tools_cfg:
        nav_cfg = (
            getattr(tools_cfg, "amap_navigation", None)
            or getattr(tools_cfg, "navigation", None)
        )
        if nav_cfg:
            nav_key = getattr(nav_cfg, "amap_key", "") or ""
            if nav_key:
                return nav_key
        weather_cfg = getattr(tools_cfg, "weather", None)
        if weather_cfg:
            weather_key = getattr(weather_cfg, "amap_key", "") or ""
            if weather_key:
                return weather_key

    return ""


def _get_timeout_sec() -> float:
    cfg = load_config()
    tools_cfg = getattr(cfg, "tools", None)
    if tools_cfg:
        nav_cfg = (
            getattr(tools_cfg, "amap_navigation", None)
            or getattr(tools_cfg, "navigation", None)
        )
        if nav_cfg:
            timeout = getattr(nav_cfg, "timeout_sec", None)
            if isinstance(timeout, (int, float)) and timeout > 0:
                return float(timeout)
        weather_cfg = getattr(tools_cfg, "weather", None)
        if weather_cfg:
            timeout = getattr(weather_cfg, "timeout_sec", None)
            if isinstance(timeout, (int, float)) and timeout > 0:
                return float(timeout)
    return 8.0


def _get_navigation_config() -> dict[str, Any]:
    """读取导航工具配置。"""
    cfg = load_config()
    tools_cfg = getattr(cfg, "tools", None)
    if tools_cfg:
        nav_cfg = getattr(tools_cfg, "amap_navigation", None)
        if nav_cfg:
            return {
                "enable_walking_route": getattr(nav_cfg, "enable_walking_route", False),
                "max_route_points": getattr(nav_cfg, "max_route_points", _DEFAULT_MAX_POINTS),
                "default_drone_location": getattr(nav_cfg, "default_drone_location", None),
                "origin_coord_system": getattr(nav_cfg, "origin_coord_system", "wgs84"),
                "merge_first_segment_offset": getattr(nav_cfg, "merge_first_segment_offset", False),
            }
    return {
        "enable_walking_route": False,
        "max_route_points": _DEFAULT_MAX_POINTS,
        "default_drone_location": None,
        "origin_coord_system": "wgs84",
        "merge_first_segment_offset": False,
    }


def _get_default_drone_location() -> list[float] | None:
    """获取默认无人机位置，优先级：环境变量 > 配置文件。

    环境变量格式：DRONE_DEFAULT_LOCATION=119.961104,30.273141
    配置文件格式：tools.amap_navigation.default_drone_location = [119.96440887042988, 30.271430272523645]

    Returns:
        [经度, 纬度] 或 None
    """
    # 优先读取环境变量
    env_location = os.getenv("DRONE_DEFAULT_LOCATION", "119.961104,30.273141").strip()
    if env_location:
        try:
            parts = env_location.split(",")
            if len(parts) == 2:
                lng = float(parts[0].strip())
                lat = float(parts[1].strip())
                return [lng, lat]
        except Exception as exc:  # pylint: disable=broad-except
            logger.warning("Failed to parse DRONE_DEFAULT_LOCATION: %s", exc)

    # 读取配置文件
    nav_cfg = _get_navigation_config()
    default_location = nav_cfg.get("default_drone_location")
    if default_location and isinstance(default_location, list) and len(default_location) == 2:
        return default_location

    return None


def _get_navigate_mode() -> str:
    """读取统一导航模式。"""
    from .pre_navigation import get_navigate_mode

    return get_navigate_mode()


def _get_realtime_rtk_location() -> list[float]:
    """严格读取实时 RTK 位置，不回退到默认点。"""
    from ...rtk.location_manager import RTKLocationManager

    manager = RTKLocationManager.get_instance()
    if not manager.is_rtk_available():
        raise RuntimeError(
            "NAVIGATE_MODE=rtk，但当前 RTK 不可用或数据已过期，无法从 /rtk/gps_position 获取实时起点"
        )
    location = manager.get_rtk_location()
    if location is None:
        raise RuntimeError(
            "NAVIGATE_MODE=rtk，但当前没有可用的 RTK 坐标"
        )
    return [float(location[0]), float(location[1])]


def _build_implicit_origin_payload() -> dict[str, Any]:
    """在未显式提供 origin 时，根据 NAVIGATE_MODE 构造起点。"""
    mode = _get_navigate_mode()
    if mode == "rtk":
        return {
            "origin": _get_realtime_rtk_location(),
            "origin_coord_system": "wgs84",
        }

    default_location = _get_default_drone_location()
    if default_location:
        return {
            "origin": default_location,
        }

    raise RuntimeError(
        "未提供起点坐标，且未配置默认无人机位置。"
        "请提供origin_lng和origin_lat参数，"
        "或设置环境变量 DRONE_DEFAULT_LOCATION=经度,纬度，"
        "或在配置文件中设置 tools.amap_navigation.default_drone_location"
    )


def _inject_implicit_origin_if_needed(nav_input: Any) -> Any:
    """为缺失 origin 的 dict 导航输入按模式补齐起点。"""
    if not isinstance(nav_input, dict):
        return nav_input
    if nav_input.get("origin") is not None:
        return nav_input
    if {"origin_lng", "origin_lat"}.issubset(nav_input.keys()):
        return nav_input
    payload = dict(nav_input)
    payload.update(_build_implicit_origin_payload())
    return payload


def _coerce_float(value: Any, field: str) -> float:
    try:
        return float(value)
    except Exception as exc:  # pylint: disable=broad-except
        raise RuntimeError(f"{field} 无法解析为数字: {value!r}") from exc


def _normalize_lng_lat(a: float, b: float) -> tuple[float, float, str]:
    cand_lnglat = (-180.0 <= a <= 180.0) and (-90.0 <= b <= 90.0)
    cand_latlng = (-180.0 <= b <= 180.0) and (-90.0 <= a <= 90.0)

    if cand_lnglat and not cand_latlng:
        return a, b, "lnglat"
    if cand_latlng and not cand_lnglat:
        return b, a, "latlng_swapped"
    if cand_lnglat and cand_latlng:
        return a, b, "ambiguous_lnglat"

    raise RuntimeError(
        f"经纬度范围异常: ({a}, {b})，经度需在[-180,180]，纬度需在[-90,90]",
    )


def _parse_coord_pair(value: Any) -> tuple[float, float, str]:
    if isinstance(value, dict):
        lng = None
        lat = None
        for key in ("lng", "lon", "longitude", "long", "x"):
            if key in value:
                lng = _coerce_float(value[key], f"{key}")
                break
        for key in ("lat", "latitude", "y"):
            if key in value:
                lat = _coerce_float(value[key], f"{key}")
                break
        if lng is not None and lat is not None:
            return _normalize_lng_lat(lng, lat)

    if isinstance(value, (list, tuple)) and len(value) >= 2:
        a = _coerce_float(value[0], "origin[0]")
        b = _coerce_float(value[1], "origin[1]")
        return _normalize_lng_lat(a, b)

    raise RuntimeError("当前位置经纬度格式不正确，应为 [lng, lat] 或 {lng, lat}")


def _parse_destination(value: Any) -> str:
    if isinstance(value, str):
        name = value.strip()
        if not name:
            raise RuntimeError("目标地点名称不能为空")
        return name

    if isinstance(value, (list, tuple)) and value:
        return _parse_destination(value[0])

    if isinstance(value, dict):
        for key in ("name", "address", "poi", "destination", "target"):
            if key in value:
                return _parse_destination(value[key])

    raise RuntimeError("目标地点名称格式不正确，应为字符串或包含 name 字段")


def _extract_list_from_text(text: str) -> Any | None:
    if not text:
        return None

    # Only parse input strictly from bracketed payloads.
    # Accept patterns like: [[lng, lat], "目标"] or [ [lng, lat] , '目标' ]
    match = re.search(r"\[\s*\[\s*[-\d.,\s]+\]\s*,\s*.+?\]", text, flags=re.S)
    if not match:
        return None

    candidate = match.group(0)
    candidate = candidate.replace("“", "\"").replace("”", "\"")

    for parser in (_try_json_loads, _try_literal_eval):
        parsed = parser(candidate)
        if parsed is not None:
            return parsed

    return None


def _try_json_loads(text: str) -> Any | None:
    try:
        return json.loads(text)
    except Exception:  # pylint: disable=broad-except
        try:
            return json.loads(text.replace("'", "\""))
        except Exception:  # pylint: disable=broad-except
            return None


def _try_literal_eval(text: str) -> Any | None:
    try:
        return ast.literal_eval(text)
    except Exception:  # pylint: disable=broad-except
        return None


def _extract_destination_from_natural_language(text: str) -> str | None:
    """从自然语言中提取目的地名称。

    支持的模式：
    - "导航到xxx"
    - "去xxx"
    - "前往xxx"
    - "在你周围100m内有xxx吗？如果有请导航到xxx"
    - "帮我找xxx"
    - "带我去xxx"

    Args:
        text: 用户输入的自然语言文本

    Returns:
        提取的目的地名称，如果无法提取则返回None
    """
    if not text:
        return None

    text = text.strip()

    # 定义引号字符
    quote_chars = r'["\'\u201c\u201d]'  # 包括 " ' " "
    non_quote_chars = r'[^"\'\u201c\u201d]'

    # 模式1: "导航到xxx" / "导航去xxx"
    patterns = [
        rf'导航(?:到|去|至)\s*{quote_chars}?({non_quote_chars}+?){quote_chars}?(?:餐厅|门口|附近|那里|那边|$|\s|，|。|！|？)',
        rf'(?:去|前往|到)\s*{quote_chars}?({non_quote_chars}+?){quote_chars}?(?:餐厅|门口|附近|那里|那边|$|\s|，|。|！|？)',
        rf'(?:帮我找|找一下|搜索)\s*{quote_chars}?({non_quote_chars}+?){quote_chars}?(?:餐厅|门口|附近|那里|那边|$|\s|，|。|！|？)',
        rf'(?:带我去|领我去)\s*{quote_chars}?({non_quote_chars}+?){quote_chars}?(?:餐厅|门口|附近|那里|那边|$|\s|，|。|！|？)',
    ]

    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            destination = match.group(1).strip()
            # 清理可能的引号和标点
            destination = re.sub(r'["\'\u201c\u201d，。！？]+$', '', destination)
            destination = re.sub(r'^["\'\u201c\u201d，。！？]+', '', destination)
            if destination:
                return destination

    # 模式2: "在你周围100m内有xxx吗？如果有请导航到xxx"
    # 优先提取"导航到xxx"中的xxx
    match = re.search(rf'(?:如果有|有的话).*?导航(?:到|去|至)\s*{quote_chars}?({non_quote_chars}+?){quote_chars}?(?:\s|$|，|。|！|？|门口|附近)', text)
    if match:
        destination = match.group(1).strip()
        destination = re.sub(r'["\'\u201c\u201d，。！？餐厅]+$', '', destination)
        destination = re.sub(r'^["\'\u201c\u201d，。！？]+', '', destination)
        if destination:
            return destination

    # 如果没有"导航到xxx"，则提取"有xxx吗"中的xxx
    match = re.search(rf'有\s*{quote_chars}?([^"\'\u201c\u201d吗？]+?){quote_chars}?\s*(?:吗|么)', text)
    if match:
        destination = match.group(1).strip()
        # 清理引号、标点和常见后缀
        destination = re.sub(r'["\'\u201c\u201d，。！？餐厅]+$', '', destination)
        destination = re.sub(r'^["\'\u201c\u201d，。！？]+', '', destination)
        if destination:
            return destination

    return None


def _build_nav_input_from_text(text: str) -> Any:
    """将自然语言或标准格式解析为导航工具输入。"""
    parsed = _extract_list_from_text(text)
    if parsed is not None:
        if isinstance(parsed, (list, tuple)) and len(parsed) >= 2:
            return [parsed[0], parsed[1]]
        if isinstance(parsed, dict):
            if "destination" in parsed or "target" in parsed or "to" in parsed:
                return _inject_implicit_origin_if_needed(parsed)
            if "origin" in parsed and "destination" in parsed:
                return parsed
        raise RuntimeError("列表格式应包含 [origin, destination]")

    destination = _extract_destination_from_natural_language(text)
    if destination:
        payload = _build_implicit_origin_payload()
        payload["destination"] = destination
        logger.info(
            "从自然语言提取目的地: %s, NAVIGATE_MODE=%s, 使用起点=%s",
            destination,
            _get_navigate_mode(),
            payload.get("origin"),
        )
        return payload

    raise RuntimeError(
        "请使用格式：导航 [[经度,纬度], \"目标地点\"] "
        "或自然语言（如：导航到xxx）。"
    )


def build_nav_input_from_text(text: str) -> Any:
    """将自然语言或标准格式解析为导航工具输入。"""
    return _build_nav_input_from_text(text)


def _parse_nav_input(nav_input: Any) -> dict[str, Any]:
    if isinstance(nav_input, dict):
        nav_input = _inject_implicit_origin_if_needed(nav_input)
        origin = (
            nav_input.get("origin")
            or nav_input.get("current")
            or nav_input.get("from")
        )
        destination = (
            nav_input.get("destination")
            or nav_input.get("target")
            or nav_input.get("to")
            or nav_input.get("name")
        )
        origin_coord_system = (
            nav_input.get("origin_coord_system")
            or nav_input.get("coord_system")
            or nav_input.get("coordsys")
        )
        max_distance = (
            nav_input.get("max_distance")
            or nav_input.get("max_distance_m")
            or nav_input.get("max_distance_meters")
        )
        if origin is None and {
            "origin_lng",
            "origin_lat",
        }.issubset(nav_input.keys()):
            origin = [
                nav_input.get("origin_lng"),
                nav_input.get("origin_lat"),
            ]
        if origin is None:
            raise RuntimeError("缺少 origin / current / from 等字段")
        if destination is None:
            raise RuntimeError("缺少 destination / target / to 等字段")
        origin_lng, origin_lat, origin_order = _parse_coord_pair(origin)
        dest_name = _parse_destination(destination)
        payload = {
            "origin_lng": origin_lng,
            "origin_lat": origin_lat,
            "origin_order": origin_order,
            "destination_name": dest_name,
        }
        if origin_coord_system:
            payload["origin_coord_system"] = str(origin_coord_system)
        parsed_max_distance = _parse_distance_value(max_distance)
        if parsed_max_distance is not None:
            payload["max_distance_m"] = parsed_max_distance
        return payload

    if isinstance(nav_input, (list, tuple)) and len(nav_input) >= 2:
        origin = nav_input[0]
        destination = nav_input[1]
        origin_lng, origin_lat, origin_order = _parse_coord_pair(origin)
        dest_name = _parse_destination(destination)
        return {
            "origin_lng": origin_lng,
            "origin_lat": origin_lat,
            "origin_order": origin_order,
            "destination_name": dest_name,
        }

    if isinstance(nav_input, str):
        return _parse_nav_input(_build_nav_input_from_text(nav_input))

    raise RuntimeError("导航输入格式不正确，应为列表、字典或包含输入的文本")


def _geocode_destination(dest_name: str, timeout_sec: float) -> list[dict[str, Any]]:
    """
    使用POI文本搜索API进行全局搜索（替代地理编码）

    注意：地理编码API只适合完整地址，不适合POI名称搜索
    POI文本搜索API才是正确的全局POI搜索方式
    """
    key = _get_amap_key()
    if not key:
        raise RuntimeError("未配置 AMAP_KEY")

    # 使用POI文本搜索API（全局搜索）
    url = "https://restapi.amap.com/v5/place/text"
    resp = requests.get(
        url,
        params={
            "key": key,
            "keywords": dest_name,
            "citylimit": "false",  # 不限制城市，全国搜索
        },
        timeout=timeout_sec,
    )
    data = resp.json()
    if data.get("status") != "1" or not data.get("pois"):
        raise RuntimeError(f"无法解析目标地点: {dest_name}")
    return data["pois"]


def _poi_search_nearby(
    origin_lng: float,
    origin_lat: float,
    keywords: str,
    timeout_sec: float,
    radius_m: int = 10000,  # 默认半径改为10km
) -> list[dict[str, Any]]:
    key = _get_amap_key()
    if not key:
        raise RuntimeError("未配置 AMAP_KEY")
    url = "https://restapi.amap.com/v5/place/around"
    resp = requests.get(
        url,
        params={
            "key": key,
            "location": f"{origin_lng},{origin_lat}",
            "keywords": keywords,
            "radius": str(radius_m),
            "sortrule": "distance",
        },
        timeout=timeout_sec,
    )
    data = resp.json()
    if data.get("status") != "1" or not data.get("pois"):
        raise RuntimeError(f"无法解析目标地点: {keywords}")
    return data["pois"]


def _convert_coords_to_gcj02(
    lng: float,
    lat: float,
    coordsys: str,
    timeout_sec: float,
) -> tuple[float, float]:
    """Convert input coordinates to GCJ-02 via Amap API."""
    key = _get_amap_key()
    if not key:
        raise RuntimeError("未配置 AMAP_KEY")
    url = "https://restapi.amap.com/v3/assistant/coordinate/convert"
    resp = requests.get(
        url,
        params={
            "key": key,
            "locations": f"{lng},{lat}",
            "coordsys": coordsys,
            "output": "json",
        },
        timeout=timeout_sec,
    )
    data = resp.json()
    if data.get("status") != "1" or not data.get("locations"):
        info = data.get("info") or "未知错误"
        raise RuntimeError(f"坐标转换失败: {info}")
    loc = str(data.get("locations")).split(";")[0]
    if "," not in loc:
        raise RuntimeError("坐标转换返回值格式不正确")
    lng_str, lat_str = loc.split(",", 1)
    return float(lng_str), float(lat_str)


def _fetch_walking_route(
    origin_lng: float,
    origin_lat: float,
    dest_lng: float,
    dest_lat: float,
    destination_id: str,
    timeout_sec: float,
) -> dict[str, Any]:
    """调用高德行人导航API获取步行路线。

    返回包含steps数组的完整响应，每个step包含转弯点polyline。
    """
    key = _get_amap_key()
    if not key:
        raise RuntimeError("未配置 AMAP_KEY")
    url = "https://restapi.amap.com/v5/direction/walking"
    resp = requests.get(
        url,
        params={
            "key": key,
            "origin": f"{origin_lng},{origin_lat}",
            "destination": f"{dest_lng},{dest_lat}",
            "destination_id": destination_id,
            "output": "json",
            "show_fields": "polyline",
        },
        timeout=timeout_sec,
    )
    data = resp.json()
    if data.get("status") != "1":
        raise RuntimeError(
            f"步行路线规划失败: {data.get('info', 'unknown error')}",
        )
    return data


def _parse_polyline(polyline: str) -> list[list[float]]:
    points: list[list[float]] = []
    for pair in polyline.split(";"):
        if not pair:
            continue
        if "," not in pair:
            continue
        lng_str, lat_str = pair.split(",", 1)
        try:
            lng = float(lng_str)
            lat = float(lat_str)
        except ValueError:
            continue
        if points and points[-1][0] == lng and points[-1][1] == lat:
            continue
        points.append([lng, lat])
    return points


def _extract_waypoints_from_walking_route(
    route_data: dict[str, Any],
    min_distance_m: float = 5.0,
) -> list[dict[str, Any]]:
    """从行人导航响应中提取转弯点（途径点）。

    转弯点定义：每个step的起点（即转弯/方向变化处）

    返回格式:
    [
      {"lng": float, "lat": float, "instruction": str, "action": str, "road": str},
      ...
    ]
    """
    waypoints: list[dict[str, Any]] = []

    route = route_data.get("route", {})
    paths = route.get("paths", [])
    if not paths:
        return waypoints

    path = paths[0]  # 取第一条路径
    steps = path.get("steps", [])

    for step in steps:
        polyline = step.get("polyline", "")
        if not polyline:
            continue

        # 提取该step的第一个点作为转弯点
        points = _parse_polyline(polyline)
        if not points:
            continue

        first_point = points[0]
        waypoint = {
            "lng": first_point[0],
            "lat": first_point[1],
            "instruction": step.get("instruction", ""),
            "action": step.get("action", ""),
            "road": step.get("road", ""),
        }

        # 避免重复点（与上一个waypoint距离<min_distance_m则跳过）
        if waypoints:
            last = waypoints[-1]
            dist = _haversine_m(
                last["lat"], last["lng"],
                waypoint["lat"], waypoint["lng"]
            )
            if dist < min_distance_m:
                continue

        waypoints.append(waypoint)

    return waypoints


def _downsample_points(points: list[list[float]], max_points: int) -> tuple[list[list[float]], int]:
    if max_points <= 0 or len(points) <= max_points:
        return points, 1
    stride = int(math.ceil(len(points) / float(max_points)))
    sampled = points[::stride]
    if sampled and sampled[-1] != points[-1]:
        sampled.append(points[-1])
    return sampled, stride


def _normalize_route_point(point: Any) -> list[float] | None:
    """Normalize one route point into ``[lng, lat]``."""
    if isinstance(point, (list, tuple)) and len(point) >= 2:
        try:
            return [float(point[0]), float(point[1])]
        except (TypeError, ValueError):
            return None

    if isinstance(point, dict):
        lng = point.get("lng")
        lat = point.get("lat")
        try:
            if lng is not None and lat is not None:
                return [float(lng), float(lat)]
        except (TypeError, ValueError):
            return None

    return None


def _points_match(left: list[float] | None, right: list[float] | None) -> bool:
    """Compare two lng/lat points with a small tolerance."""
    if left is None or right is None:
        return False
    return abs(left[0] - right[0]) <= 1e-7 and abs(left[1] - right[1]) <= 1e-7


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _bearing_deg(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """计算从点1到点2的方位角（逆时针）。

    返回值定义：
    - 0度 = 正北
    - 90度 = 正西
    - 180度 = 正南
    - 270度 = 正东
    """
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dlambda = math.radians(lng2 - lng1)
    y = math.sin(dlambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlambda)
    bearing_clockwise = math.degrees(math.atan2(y, x))
    # 转换为逆时针：用360度减去顺时针角度，然后归一化到[0, 360)
    bearing_counterclockwise = (360.0 - bearing_clockwise) % 360.0
    return bearing_counterclockwise


def _build_navigation_result(nav: dict[str, Any]) -> dict[str, Any]:
    timeout_sec = _get_timeout_sec()
    nav_config = _get_navigation_config()  # 新增：读取配置
    origin_coord_system = str(
        nav.get("origin_coord_system") or nav_config.get("origin_coord_system") or "wgs84"
    ).strip().lower()
    if origin_coord_system in {"wgs84", "gps"}:
        converted_lng, converted_lat = _convert_coords_to_gcj02(
            nav["origin_lng"],
            nav["origin_lat"],
            coordsys="gps",
            timeout_sec=timeout_sec,
        )
        nav["origin_lng"] = converted_lng
        nav["origin_lat"] = converted_lat
        nav["origin_order"] = "gcj02"
    elif origin_coord_system in {"gcj02", "gcj", "amap", "autonavi"}:
        nav["origin_order"] = nav.get("origin_order") or "gcj02"

    # 默认搜索半径10km，如果没找到则降级到地理编码
    default_radius_m = 10000
    fallback_to_geocode = False
    distance_warning = None

    logger.info(
        "destination: %s, position: (%s, %s)",
        nav["destination_name"],
        nav["origin_lng"],
        nav["origin_lat"],
    )
    try:
        dest_candidates = _poi_search_nearby(
            nav["origin_lng"],
            nav["origin_lat"],
            nav["destination_name"],
            timeout_sec,
            radius_m=default_radius_m,
        )
        logger.info("dest_candidates: %s", dest_candidates)
    except RuntimeError:
        # POI周边搜索失败，降级到地理编码
        logger.warning(
            "POI周边搜索失败（半径%dm内无结果），降级到地理编码: %s",
            default_radius_m,
            nav["destination_name"]
        )
        fallback_to_geocode = True
        dest_candidates = _geocode_destination(
            nav["destination_name"],
            timeout_sec,
        )

    top = dest_candidates[0]
    dest_loc = top.get("location", "")
    poi_id = top.get("id", "")
    if not dest_loc or "," not in dest_loc:
        raise RuntimeError("目标地点解析结果缺少坐标")
    dest_lng_str, dest_lat_str = dest_loc.split(",", 1)
    dest_lng = float(dest_lng_str)
    dest_lat = float(dest_lat_str)

    # 如果使用了地理编码降级，计算实际距离并生成警告信息
    if fallback_to_geocode:
        actual_distance_m = _haversine_m(
            nav["origin_lat"],
            nav["origin_lng"],
            dest_lat,
            dest_lng,
        )
        # 格式化距离显示
        if actual_distance_m >= 1000:
            distance_str = f"{actual_distance_m / 1000:.1f}公里"
        else:
            distance_str = f"{int(actual_distance_m)}米"

        distance_warning = (
            f"附近{default_radius_m / 1000:.0f}公里没有您所导航的目标，"
            f"最近的目标地点距您{distance_str}"
        )
        logger.info("地理编码降级结果: %s, 距离=%s", top.get("name"), distance_str)

    # 新增：条件性调用行人导航API
    route_error = None
    sampled_points: list[list[float]] = []
    waypoints: list[dict[str, Any]] = []
    stride = 1
    route_meta: dict[str, Any] = {
        "distance_m": None,
        "duration_s": None,
    }
    route_type = "none"

    if nav_config["enable_walking_route"]:
        try:
            logger.info(
                "position: (%s), destination: (%s), poi_id: %s",
                (nav["origin_lng"], nav["origin_lat"]),
                (dest_lng, dest_lat),
                poi_id,
            )
            walking_data = _fetch_walking_route(
                nav["origin_lng"],
                nav["origin_lat"],
                dest_lng,
                dest_lat,
                str(poi_id) if poi_id else None,
                timeout_sec,
            )

            # 提取转弯点
            waypoints = _extract_waypoints_from_walking_route(
                walking_data,
            )

            # 提取完整路径点
            route = walking_data.get("route", {})
            paths = route.get("paths", [])
            if paths:
                path = paths[0]
                route_meta["distance_m"] = path.get("distance")
                route_meta["duration_s"] = path.get("duration")

                # 合并所有step的polyline
                all_points: list[list[float]] = []
                for step in path.get("steps", []):
                    polyline = step.get("polyline", "")
                    if polyline:
                        all_points.extend(_parse_polyline(polyline))

                # 下采样
                if all_points:
                    sampled_points, stride = _downsample_points(
                        all_points,
                        nav_config["max_route_points"]
                    )
                    route_type = "walking"

        except Exception as exc:  # pylint: disable=broad-except
            logger.warning("Walking route fetch failed: %s", exc)
            route_error = str(exc)

    air_distance_m = _haversine_m(
        nav["origin_lat"],
        nav["origin_lng"],
        dest_lat,
        dest_lng,
    )
    bearing = _bearing_deg(
        nav["origin_lat"],
        nav["origin_lng"],
        dest_lat,
        dest_lng,
    )

    # candidates: list[dict[str, Any]] = []
    # for item in dest_candidates[:5]:
    #     loc = item.get("location", "")
    #     lng = None
    #     lat = None
    #     if "," in loc:
    #         lng_str, lat_str = loc.split(",", 1)
    #         try:
    #             lng = float(lng_str)
    #             lat = float(lat_str)
    #         except ValueError:
    #             lng = None
    #             lat = None
    #     candidates.append(
    #         {
    #             "name": item.get("name") or item.get("formatted_address"),
    #             "formatted_address": item.get("address")
    #             or item.get("formatted_address"),
    #             "adcode": item.get("adcode"),
    #             "lng": lng,
    #             "lat": lat,
    #         },
    #     )

    result: dict[str, Any] = {
        "ok": True,
        "origin": {
            "lng": nav["origin_lng"],
            "lat": nav["origin_lat"],
            "order": nav.get("origin_order") or "gcj02",
        },
        "destination": {
            "name": nav["destination_name"],
            "lng": dest_lng,
            "lat": dest_lat,
            "formatted_address": top.get("address")
            or top.get("formatted_address"),
            "adcode": top.get("adcode"),
        },
        "vector": {
            "bearing_deg": bearing,
            "air_distance_m": round(air_distance_m, 2),
            "delta_lng": round(dest_lng - nav["origin_lng"], 8),
            "delta_lat": round(dest_lat - nav["origin_lat"], 8),
        },
        "route": {
            "type": route_type,  # 修改：动态类型
            "strategy": None,
            "points": sampled_points,
            "points_total": len(sampled_points) * stride if sampled_points else 0,
            "points_stride": stride,
            "waypoints": waypoints,  # 新增：转弯点数组
            "waypoints_total": len(waypoints),  # 新增：转弯点总数
            **route_meta,
        },
        # "candidates": candidates,
    }

    # 添加距离警告信息（如果有）
    if distance_warning:
        result["distance_warning"] = distance_warning

    if route_error:
        result["ok"] = False
        result["route_error"] = route_error

    return result


async def amap_navigation(
    destination: Any,
    origin_lng: float | None = None,
    origin_lat: float | None = None,
    max_distance: float | None = None,
    origin_coord_system: str | None = None,
    **kwargs,
) -> ToolResponse:
    """高德地图导航工具。

    根据起点和目的地，规划导航路线并返回路径信息。

    环境变量：
        NAVIGATE_MODE:
            - pre_navigation: 优先从 data/rtk/pre_navigate.json 读取当前预设路径
            - default_location: 使用默认起始点算路
            - rtk: 直接从 /rtk/gps_position 读取实时 RTK 坐标作为起点算路

    Args:
        destination: 目的地名称，如"天安门"、"星巴克"、"乡村基餐厅"等
        origin_lng: 起点经度。如果不提供，将按 NAVIGATE_MODE 选择起点来源
        origin_lat: 起点纬度。如果不提供，将按 NAVIGATE_MODE 选择起点来源

    Returns:
        包含导航信息的JSON字符串，包括：
        - origin: 起点坐标信息
        - destination: 目的地详细信息（名称、坐标、地址）
        - vector: 方向向量（方位角、直线距离）
        - route: 路线信息（路径点、转弯点、距离、时长）

    Examples:
        # 使用默认起点导航到目的地
        amap_navigation(destination="天安门")

        # 指定起点和目的地
        amap_navigation(destination="星巴克", origin_lng=116.397, origin_lat=39.908)

        # 启用预规划导航模式
        export NAVIGATE_MODE=pre_navigation
        amap_navigation(destination="任意目标")  # 将使用当前预设路线

    Notes:
        - 如果不提供起点坐标，需要配置默认无人机位置：
          环境变量: DRONE_DEFAULT_LOCATION=经度,纬度
          或配置文件: tools.amap_navigation.default_drone_location = [经度, 纬度]
        - 当 NAVIGATE_MODE=rtk 时，不传 origin 的情况下会强制读取实时 RTK(WGS84/GPS) 坐标，并在请求高德前转换到 GCJ02
        - 目的地会通过高德POI搜索API查找最近的匹配点
        - 如果配置了enable_walking_route=true，会返回详细的步行路线
        - 预规划模式下，destination参数会被忽略，直接使用预设路径
    """
    try:
        # 检查是否启用预规划导航
        from .pre_navigation import get_pre_navigation_result_if_enabled

        pre_result = get_pre_navigation_result_if_enabled()
        if pre_result is not None:
            # 使用预规划路径，跳过高德API调用
            text = json.dumps(pre_result, ensure_ascii=False, indent=2)
            return _text_response(text)

        if isinstance(destination, (dict, list, tuple)):
            nav_input = destination
        else:
            # 构造导航输入
            if origin_lng is not None and origin_lat is not None:
                # 用户提供了起点坐标
                nav_input = {
                    "origin": [origin_lng, origin_lat],
                    "destination": destination,
                }
            else:
                nav_input = _build_implicit_origin_payload()
                nav_input["destination"] = destination
        if max_distance is not None:
            nav_input = dict(nav_input)
            nav_input["max_distance"] = max_distance
        if origin_coord_system:
            nav_input = dict(nav_input)
            nav_input["origin_coord_system"] = origin_coord_system
        if kwargs:
            nav_input = dict(nav_input)
            nav_input.update(kwargs)

        nav = await asyncio.to_thread(_parse_nav_input, nav_input)
        result = await asyncio.to_thread(_build_navigation_result, nav)
        max_distance_m = nav.get("max_distance_m")
        if max_distance_m is not None:
            distance_m = float(result.get("vector", {}).get("air_distance_m") or 0.0)
            if distance_m > float(max_distance_m):
                formatted = (
                    str(int(max_distance_m))
                    if float(max_distance_m).is_integer()
                    else f"{float(max_distance_m):g}"
                )
                return _text_response(f"{formatted}m内没有{nav.get('destination_name')}")
        text = json.dumps(result, ensure_ascii=False, indent=2)
        return _text_response(text)
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("amap_navigation failed: %s", exc)
        return _text_response(f"导航失败：{exc}")

def convert_navigation_result_to_ros_waypoints(
    navigation_result: dict[str, Any]
) -> dict[str, Any]:
    """将导航结果转换为ROS消息格式的途径点列表。

    Args:
        navigation_result: amap_navigation返回的导航结果字典

    Returns:
        包含途径点列表的字典，格式为：
        {
            "type": "navigation",
            "waypoints": [
                {"position": [lng, lat], "bearing": deg, "distance": m},
                ...
            ],
            "total_distance": m,
            "total_waypoints": n
        }

    途径点说明：
        - position: [经度, 纬度]
        - bearing: 方位角（度），0=正北，90=正西，180=正南，270=正东（逆时针）
        - distance: 到下一途径点的距离（米），最后一个途径点为0

    示例：
        result = json.loads(tool_response.content[0]['text'])
        ros_waypoints = convert_navigation_result_to_ros_waypoints(result)
        ros_prompt = json.dumps(ros_waypoints, ensure_ascii=False)
    """
    # 检查是否是预规划导航结果（已经包含格式化好的waypoints）
    if navigation_result.get("source") == "pre_navigation":
        route = navigation_result.get("route", {})
        waypoints = route.get("waypoints", [])
        if waypoints and all(
            isinstance(wp, dict) and "position" in wp and "bearing" in wp and "distance" in wp
            for wp in waypoints
        ):
            # 预规划导航的waypoints已经是正确格式，直接返回
            total_distance = route.get("distance_m", 0.0)
            return {
                "type": "navigation",
                "waypoints": waypoints,
                "total_distance": total_distance,
                "total_waypoints": len(waypoints),
            }

    # 允许 ok=false 时继续尝试使用起点/终点生成简化路径点
    if navigation_result.get("ok") is False:
        logger.warning("导航结果状态为失败，尝试使用起点/终点生成简化路径点")

    route = navigation_result.get("route", {})
    points_data = route.get("points") or route.get("waypoints") or []

    if not points_data:
        # 如果没有points/waypoints，使用起点和终点
        origin = navigation_result.get("origin", {})
        destination = navigation_result.get("destination", {})
        vector = navigation_result.get("vector", {})

        ros_waypoints = [
            {
                "position": [origin.get("lng"), origin.get("lat")],
                "bearing": vector.get("bearing_deg", 0.0),
                "distance": vector.get("air_distance_m", 0.0),
            },
            {
                "position": [destination.get("lng"), destination.get("lat")],
                "bearing": 0.0,
                "distance": 0.0,
            },
        ]

        return {
            "type": "navigation",
            "waypoints": ros_waypoints,
            "total_distance": vector.get("air_distance_m", 0.0),
            "total_waypoints": 2,
        }

    origin = navigation_result.get("origin", {})
    destination = navigation_result.get("destination", {})
    source_points = [
        point
        for point in (_normalize_route_point(item) for item in points_data)
        if point is not None
    ]
    origin_point = _normalize_route_point(
        [origin.get("lng"), origin.get("lat")]
        if isinstance(origin, dict)
        else origin
    )
    destination_point = _normalize_route_point(
        [destination.get("lng"), destination.get("lat")]
        if isinstance(destination, dict)
        else destination
    )

    if origin_point is not None and (
        not source_points or not _points_match(source_points[0], origin_point)
    ):
        source_points.insert(0, origin_point)

    if destination_point is not None and (
        not source_points or not _points_match(source_points[-1], destination_point)
    ):
        source_points.append(destination_point)

    # 构建途径点列表
    ros_waypoints = []
    for i, waypoint in enumerate(source_points):
        lng = waypoint[0]
        lat = waypoint[1]

        # 计算到下一个途径点的方位角和距离
        if i < len(source_points) - 1:
            next_waypoint = source_points[i + 1]
            next_lng = next_waypoint[0]
            next_lat = next_waypoint[1]
            bearing = _bearing_deg(lat, lng, next_lat, next_lng)
            distance = _haversine_m(lat, lng, next_lat, next_lng)
        else:
            # 最后一个途径点
            bearing = 0.0
            distance = 0.0

        ros_waypoints.append({
            "position": [lng, lat],
            "bearing": round(bearing, 2),
            "distance": round(distance, 2),
        })

    filtered_waypoints = []
    for i, wp in enumerate(ros_waypoints):
        if i == len(ros_waypoints) - 1 or wp["distance"] > 0:
            filtered_waypoints.append(wp)

    ros_waypoints = filtered_waypoints

    # 计算总距离
    total_distance = route.get("distance_m")
    if total_distance is not None:
        try:
            total_distance = float(total_distance)
        except (TypeError, ValueError):
            total_distance = sum(wp["distance"] for wp in ros_waypoints)
    else:
        total_distance = sum(wp["distance"] for wp in ros_waypoints)

    return {
        "type": "navigation",
        "waypoints": ros_waypoints,
        "total_distance": round(total_distance, 2),
        "total_waypoints": len(ros_waypoints),
        "origin": navigation_result.get("origin"),
        "destination": navigation_result.get("destination"),
    }

def _bearing_to_vector(bearing_deg: float, distance_m: float) -> tuple[float, float]:
    rad = math.radians(bearing_deg)
    east_m = -math.sin(rad) * distance_m
    north_m = math.cos(rad) * distance_m
    return east_m, north_m


def _vector_to_bearing(east_m: float, north_m: float) -> tuple[float, float]:
    distance_m = math.sqrt(east_m ** 2 + north_m ** 2)
    if distance_m < 0.01:  # 距离太小，返回0
        return 0.0, 0.0

    # 计算方位角（逆时针）
    bearing_rad = math.atan2(-east_m, north_m)
    bearing_deg = math.degrees(bearing_rad)
    if bearing_deg < 0:
        bearing_deg += 360.0

    return bearing_deg, distance_m

def _merge_first_segment_offset(
    waypoints_list: list[dict[str, Any]],
    amap_waypoints: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """
    将第一段移动矢量分解并累加到后续路径

    背景：
    - 第一个途径点是真实起始点A
    - 第二个途径点是高德API返回的局部起始点B
    - A到B的移动是为了对齐高德API的起点，需要将这个偏移分解并累加到后续路径中

    处理逻辑：
    1. 判断是否需要纠偏：如果A→B和B→C的角度差 < 10度，不纠偏
    2. 将A→B的矢量分解为与B→C平行和垂直的两个分量
    3. 将平行分量累加到B→C（第二段）
    4. 根据高德API的route.waypoints识别第二个转折点，将垂直分量累加到转折点后的第一段
    5. 如果没有第二个转折点，在终点前添加垂直分量作为新的路径段

    Args:
        waypoints_list: ROS途径点列表
        amap_waypoints: 高德API返回的route.waypoints（转折点列表）

    Returns:
        矢量累加后的途径点列表（不包含第一个点A→B）
    """
    if len(waypoints_list) < 2:
        return waypoints_list

    first_bearing = waypoints_list[0]["bearing"]
    first_distance = waypoints_list[0]["distance"]
    second_bearing = waypoints_list[1]["bearing"]

    # 规则1：如果角度差 < 10度，不需要纠偏，直接跳过第一个点
    angle_diff = abs(first_bearing - second_bearing)
    if angle_diff > 180:
        angle_diff = 360 - angle_diff

    if angle_diff < 10:
        logger.info(
            "矢量累加：第一段bearing=%.2f°, 第二段bearing=%.2f°, 角度差=%.2f° < 10°，不需要纠偏，跳过第一段",
            first_bearing, second_bearing, angle_diff
        )
        # 跳过第一个点，从第二个点开始
        return waypoints_list[1:]

    logger.info(
        "矢量累加：第一段bearing=%.2f°, 第二段bearing=%.2f°, 角度差=%.2f° >= 10°，需要纠偏",
        first_bearing, second_bearing, angle_diff
    )

    # 计算第一段的矢量分量（东向和北向）
    east_offset, north_offset = _bearing_to_vector(first_bearing, first_distance)

    # 计算第二段的方向向量（单位向量）
    second_rad = math.radians(second_bearing)
    second_east_unit = -math.sin(second_rad)
    second_north_unit = math.cos(second_rad)

    # 将第一段矢量分解为与第二段平行和垂直的分量
    # 平行分量 = (offset · second_unit) * second_unit
    dot_product = east_offset * second_east_unit + north_offset * second_north_unit
    parallel_east = dot_product * second_east_unit
    parallel_north = dot_product * second_north_unit

    # 垂直分量 = offset - parallel
    perpendicular_east = east_offset - parallel_east
    perpendicular_north = north_offset - parallel_north

    logger.info(
        "矢量分解：平行分量=(%.2f, %.2f)m, 垂直分量=(%.2f, %.2f)m",
        parallel_east, parallel_north, perpendicular_east, perpendicular_north
    )

    result = []

    # 第二段：累加平行分量
    second = waypoints_list[1].copy()
    east2, north2 = _bearing_to_vector(second["bearing"], second["distance"])
    east_merged = parallel_east + east2
    north_merged = parallel_north + north2
    merged_bearing, merged_distance = _vector_to_bearing(east_merged, north_merged)

    second["bearing"] = round(merged_bearing, 2)
    second["distance"] = round(merged_distance, 2)
    second["position"] = waypoints_list[0]["position"]
    result.append(second)

    logger.info(
        "第二段累加平行分量后：bearing=%.2f° → %.2f°, distance=%.2fm → %.2fm",
        second_bearing, merged_bearing,
        waypoints_list[1]["distance"], merged_distance
    )

    # 复制中间的点
    for i in range(2, len(waypoints_list)):
        result.append(waypoints_list[i].copy())

    # 找到第二个转折点（route.waypoints中的第二个）
    second_waypoint_index = None
    if amap_waypoints and len(amap_waypoints) >= 2:
        second_waypoint_lng = amap_waypoints[1].get("lng")
        second_waypoint_lat = amap_waypoints[1].get("lat")

        # 在result中找到匹配的点
        for idx, wp in enumerate(result):
            wp_lng, wp_lat = wp["position"]
            if abs(wp_lng - second_waypoint_lng) < 1e-6 and abs(wp_lat - second_waypoint_lat) < 1e-6:
                second_waypoint_index = idx
                break

    # 计算垂直分量的大小
    perpendicular_bearing, perpendicular_distance = _vector_to_bearing(
        perpendicular_east, perpendicular_north
    )

    if perpendicular_distance >= 0.01:  # 垂直分量足够大才处理
        if second_waypoint_index is not None and second_waypoint_index + 1 < len(result):
            # 规则2：将垂直分量累加到第二个转折点后的第一段
            next_idx = second_waypoint_index + 1
            wp_next = result[next_idx]
            next_bearing = wp_next["bearing"]
            next_distance = wp_next["distance"]

            east_next, north_next = _bearing_to_vector(next_bearing, next_distance)
            east_merged_next = perpendicular_east + east_next
            north_merged_next = perpendicular_north + north_next
            merged_bearing_next, merged_distance_next = _vector_to_bearing(
                east_merged_next, north_merged_next
            )

            wp_next["bearing"] = round(merged_bearing_next, 2)
            wp_next["distance"] = round(merged_distance_next, 2)

            logger.info(
                "第二个转折点后累加垂直分量：bearing=%.2f° → %.2f°, distance=%.2fm → %.2fm",
                next_bearing, merged_bearing_next,
                next_distance, merged_distance_next
            )
        else:
            # 规则3：没有第二个转折点，在终点前添加垂直分量作为新的路径段
            if len(result) >= 1:
                # 获取倒数第二个点的位置（如果存在）
                if len(result) >= 2:
                    second_last_position = result[-2]["position"]
                else:
                    second_last_position = waypoints_list[0]["position"]  # 使用真实起点A的位置

                # 在终点前插入垂直分量路径段
                result.insert(-1, {
                    "position": second_last_position,
                    "bearing": round(perpendicular_bearing, 2),
                    "distance": round(perpendicular_distance, 2)
                })

                logger.info(
                    "没有第二个转折点，在终点前添加垂直分量路径段：bearing=%.2f°, distance=%.2fm",
                    perpendicular_bearing, perpendicular_distance
                )

    return result


def convert_navigation_result_to_ros_prompt(
    navigation_result: dict[str, Any],
    merge_first_offset: bool = False,
) -> str:
    """将导航结果转换为ROS消息的prompt字符串（JSON格式的途径点列表）。

    直接返回途径点列表的JSON字符串，不包含额外的元数据。

    Args:
        navigation_result: amap_navigation返回的导航结果字典
        merge_first_offset: 是否将第一段移动矢量累加到后续路径（默认True）

    Returns:
        JSON格式的途径点列表字符串，格式为：
        [
            {"position": [lng, lat], "bearing": deg, "distance": m},
            {"position": [lng, lat], "bearing": deg, "distance": m},
            ...
        ]

    Example:
        result = json.loads(tool_response.content[0]['text'])
        ros_prompt = convert_navigation_result_to_ros_prompt(result)
        # 发送到ROS: msg.prompt = ros_prompt
        # 结果示例：
        # [
        #   {"position": [119.964449, 30.271319], "bearing": 75.85, "distance": 53.68},
        #   {"position": [119.964991, 30.271437], "bearing": 347.71, "distance": 36.99},
        #   {"position": [119.964909, 30.271762], "bearing": 0.0, "distance": 0.0}
        # ]
    """
    waypoints_dict = convert_navigation_result_to_ros_waypoints(navigation_result)
    waypoints = waypoints_dict["waypoints"]

    # 如果启用矢量累加且有足够的途径点，进行累加处理
    if merge_first_offset and len(waypoints) >= 2:
        # 提取高德API返回的转折点
        route = navigation_result.get("route", {})
        amap_waypoints = route.get("waypoints", [])
        waypoints = _merge_first_segment_offset(waypoints, amap_waypoints)

    # 只返回waypoints列表，不包含其他元数据
    return json.dumps(waypoints, ensure_ascii=False)
