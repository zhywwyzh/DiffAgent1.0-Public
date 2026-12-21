# -*- coding: utf-8 -*-
"""预规划导航路径解析与运行时轮转管理。

默认从 ``data/rtk/pre_navigate.json`` 读取多条预设路线。
通过 ``NAVIGATE_MODE`` 统一控制导航起点来源：

- ``pre_navigation``: 使用预设路线
- ``default_location``: 使用默认起始点
- ``rtk``: 使用 `/rtk/gps_position` 的实时 RTK 位置
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_DEFAULT_PRE_NAVIGATE_FILE = "data/rtk/pre_navigate.json"
_DEFAULT_NAVIGATE_MODE = "default_location"
_NAVIGATE_MODE_ALIASES = {
    "pre_navigation": "pre_navigation",
    "pre": "pre_navigation",
    "preset": "pre_navigation",
    "default_location": "default_location",
    "default": "default_location",
    "drone_default": "default_location",
    "rtk": "rtk",
    "gps": "rtk",
    "gps_position": "rtk",
}


def _resolve_pre_navigate_path(path: str) -> Path:
    """将相对路径转换为基于 CoPaw 根目录的绝对路径。"""
    path_obj = Path(path)
    if path_obj.is_absolute():
        return path_obj
    copaw_root = Path(__file__).parent.parent.parent.parent.parent
    return copaw_root / path


def get_navigate_mode() -> str:
    """返回统一导航模式。"""
    raw = os.environ.get("NAVIGATE_MODE", _DEFAULT_NAVIGATE_MODE).strip().lower()
    if not raw:
        return _DEFAULT_NAVIGATE_MODE
    normalized = _NAVIGATE_MODE_ALIASES.get(raw)
    if normalized:
        return normalized
    logger.warning(
        "未知 NAVIGATE_MODE=%r，回退到默认模式 %s",
        raw,
        _DEFAULT_NAVIGATE_MODE,
    )
    return _DEFAULT_NAVIGATE_MODE


def is_pre_navigation_mode() -> bool:
    """当前是否处于预设路线模式。"""
    return get_navigate_mode() == "pre_navigation"


def _normalize_waypoint(item: Any, route_index: int, waypoint_index: int) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError(
            f"routes[{route_index}][{waypoint_index}] 必须是对象，当前为 {type(item).__name__}",
        )

    position = item.get("position")
    if not isinstance(position, (list, tuple)) or len(position) != 2:
        raise ValueError(
            f"routes[{route_index}][{waypoint_index}].position 必须是 [lng, lat]",
        )

    try:
        lng = float(position[0])
        lat = float(position[1])
        bearing = float(item["bearing"])
        distance = float(item["distance"])
    except KeyError as exc:
        raise ValueError(
            f"routes[{route_index}][{waypoint_index}] 缺少字段: {exc.args[0]}",
        ) from exc
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"routes[{route_index}][{waypoint_index}] 字段类型非法: {exc}",
        ) from exc

    return {
        "position": [lng, lat],
        "bearing": bearing,
        "distance": distance,
    }


def parse_pre_navigate_json(file_path: str | None = None) -> list[list[dict[str, Any]]]:
    """解析多路线预规划 JSON 文件。"""
    resolved_path = _resolve_pre_navigate_path(file_path or _DEFAULT_PRE_NAVIGATE_FILE)
    if not resolved_path.exists():
        raise FileNotFoundError(f"预规划导航文件不存在: {resolved_path}")

    try:
        payload = json.loads(resolved_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"预规划导航 JSON 格式错误: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError("预规划导航 JSON 顶层必须是对象")

    routes = payload.get("routes")
    if not isinstance(routes, list) or not routes:
        raise ValueError("预规划导航 JSON 必须包含非空 routes 数组")

    normalized_routes: list[list[dict[str, Any]]] = []
    for route_index, route in enumerate(routes):
        if not isinstance(route, list) or not route:
            raise ValueError(f"routes[{route_index}] 必须是非空数组")
        normalized_route = [
            _normalize_waypoint(item, route_index, waypoint_index)
            for waypoint_index, item in enumerate(route)
        ]
        normalized_routes.append(normalized_route)
    return normalized_routes


class PreNavigationState:
    """线程安全的预规划路线运行时状态。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._routes: list[list[dict[str, Any]]] = []
        self._current_route_index = 0
        self._resolved_path: str | None = None
        self._file_mtime_ns: int | None = None

    def _load_routes_locked(self, file_path: str | None = None, *, force_reload: bool = False) -> str:
        resolved_path = _resolve_pre_navigate_path(file_path or _DEFAULT_PRE_NAVIGATE_FILE)
        stat_result = resolved_path.stat()
        resolved = str(resolved_path)

        should_reload = force_reload
        if self._resolved_path != resolved:
            should_reload = True
        elif self._file_mtime_ns != int(stat_result.st_mtime_ns):
            should_reload = True
        elif not self._routes:
            should_reload = True

        if should_reload:
            self._routes = parse_pre_navigate_json(resolved)
            self._current_route_index = 0
            self._resolved_path = resolved
            self._file_mtime_ns = int(stat_result.st_mtime_ns)
            logger.info(
                "已加载预规划路线: file=%s routes=%d",
                resolved,
                len(self._routes),
            )
        return resolved

    def reset(self, file_path: str | None = None) -> dict[str, Any]:
        with self._lock:
            resolved = self._load_routes_locked(file_path, force_reload=True)
            return self.get_status(file_path=resolved)

    def get_status(self, file_path: str | None = None) -> dict[str, Any]:
        with self._lock:
            resolved = self._load_routes_locked(file_path)
            total_routes = len(self._routes)
            exhausted = self._current_route_index >= total_routes
            return {
                "navigate_mode": get_navigate_mode(),
                "enabled": is_pre_navigation_mode(),
                "selected": is_pre_navigation_mode(),
                "current_route_index": self._current_route_index,
                "total_routes": total_routes,
                "remaining_routes": max(total_routes - self._current_route_index, 0),
                "exhausted": exhausted,
                "file_path": resolved,
            }

    def peek_current_route(
        self,
        file_path: str | None = None,
    ) -> tuple[int, int, list[dict[str, Any]], str] | None:
        with self._lock:
            resolved = self._load_routes_locked(file_path)
            total_routes = len(self._routes)
            if self._current_route_index >= total_routes:
                return None
            route_index = self._current_route_index
            route = copy.deepcopy(self._routes[route_index])
            return route_index, total_routes, route, resolved

    def mark_route_published(self, route_index: int, file_path: str | None = None) -> bool:
        with self._lock:
            resolved = self._load_routes_locked(file_path)
            total_routes = len(self._routes)
            if route_index < 0 or route_index >= total_routes:
                logger.warning(
                    "忽略非法预规划路线序号推进: file=%s route_index=%s total=%s",
                    resolved,
                    route_index,
                    total_routes,
                )
                return False
            if route_index != self._current_route_index:
                logger.info(
                    "预规划路线序号未推进，因为当前序号已变化: file=%s current=%s expected=%s",
                    resolved,
                    self._current_route_index,
                    route_index,
                )
                return False
            self._current_route_index += 1
            logger.info(
                "预规划路线序号已推进: file=%s next_route_index=%s total_routes=%s",
                resolved,
                self._current_route_index,
                total_routes,
            )
            return True


_pre_navigation_state: PreNavigationState | None = None
_pre_navigation_state_lock = threading.Lock()


def get_pre_navigation_state() -> PreNavigationState:
    global _pre_navigation_state
    if _pre_navigation_state is None:
        with _pre_navigation_state_lock:
            if _pre_navigation_state is None:
                _pre_navigation_state = PreNavigationState()
    return _pre_navigation_state


def reset_pre_navigation_runtime(file_path: str | None = None) -> dict[str, Any]:
    """重置预规划路线运行时状态。"""
    return get_pre_navigation_state().reset(file_path=file_path)


def get_pre_navigation_status(file_path: str | None = None) -> dict[str, Any]:
    """返回预规划路线当前运行时状态。"""
    return get_pre_navigation_state().get_status(file_path=file_path)


def mark_pre_navigation_route_published(route_index: int, file_path: str | None = None) -> bool:
    """标记某条预规划路线已成功发布。"""
    return get_pre_navigation_state().mark_route_published(route_index, file_path=file_path)


def build_pre_navigation_result(
    waypoints: list[dict[str, Any]] | None = None,
    file_path: str | None = None,
    route_index: int | None = None,
    route_total: int | None = None,
) -> dict[str, Any]:
    """构建与 amap_navigation 返回值兼容的预规划导航结果。"""
    resolved = _resolve_pre_navigate_path(file_path or _DEFAULT_PRE_NAVIGATE_FILE)

    if waypoints is None:
        current_route = get_pre_navigation_state().peek_current_route(str(resolved))
        if current_route is None:
            raise ValueError(f"预规划路线已全部执行完毕: {resolved}")
        route_index, route_total, waypoints, resolved_str = current_route
        resolved = Path(resolved_str)

    if not waypoints:
        raise ValueError("途径点列表为空")

    first_point = waypoints[0]
    origin_lng, origin_lat = first_point["position"]
    last_point = waypoints[-1]
    dest_lng, dest_lat = last_point["position"]
    total_distance = sum(float(wp.get("distance", 0.0) or 0.0) for wp in waypoints)

    from .amap_navigation import _bearing_deg, _haversine_m

    air_distance = _haversine_m(origin_lat, origin_lng, dest_lat, dest_lng)
    bearing = _bearing_deg(origin_lat, origin_lng, dest_lat, dest_lng)

    return {
        "ok": True,
        "source": "pre_navigation",
        "route_index": int(route_index) if route_index is not None else None,
        "route_total": int(route_total) if route_total is not None else None,
        "route_file": str(resolved),
        "origin": {
            "lng": origin_lng,
            "lat": origin_lat,
            "coord_system": "gcj02",
        },
        "destination": {
            "name": "预设目标点",
            "lng": dest_lng,
            "lat": dest_lat,
            "address": f"预设路径终点 ({dest_lng:.6f}, {dest_lat:.6f})",
            "coord_system": "gcj02",
        },
        "vector": {
            "bearing_deg": bearing,
            "air_distance_m": air_distance,
        },
        "route": {
            "ok": True,
            "distance_m": total_distance,
            "duration_sec": total_distance / 1.2,
            "waypoints": copy.deepcopy(waypoints),
            "points": copy.deepcopy(waypoints),
        },
    }


def get_pre_navigation_result_if_enabled(
    file_path: str | None = None,
) -> dict[str, Any] | None:
    """如果启用了预规划导航且仍有剩余路线，则返回当前路线。"""
    if not is_pre_navigation_mode():
        return None

    try:
        current_route = get_pre_navigation_state().peek_current_route(file_path)
        if current_route is None:
            logger.info("预规划路线已全部执行完成，回退到正常地图导航逻辑")
            return None
        route_index, route_total, waypoints, resolved = current_route
        result = build_pre_navigation_result(
            waypoints=waypoints,
            file_path=resolved,
            route_index=route_index,
            route_total=route_total,
        )
        logger.info(
            "使用预规划导航路径: route_index=%d route_total=%d waypoints=%d",
            route_index,
            route_total,
            len(waypoints),
        )
        return result
    except Exception as exc:
        logger.error("加载预规划导航路径失败: %s", exc)
        return None
