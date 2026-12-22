# -*- coding: utf-8 -*-
"""Session manager for CoPaw flight-task execution."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from agentscope.message import ToolUseBlock
from agentscope.tool import Toolkit

from ..app.console_push_store import append as push_console_message
from ..app.runner.manager import ChatManager
from ..app.runner.utils import build_env_context
from ..agents.tools import (
    analyze_current_camera_stream,
    capture_ros_mission_stream,
    get_weather,
    amap_navigation,
    summary_video_stream,
    vision_analyze_stream,
)
from ..agents.tools.vision_analyze import extract_vision_failure_message
from ..agents.tools.vision_analyze.settings import load_vision_settings
from ..config import load_config
from ..constant import WORKING_DIR
from .models import (
    DEFAULT_FLIGHT_TASK_ID,
    DEFAULT_HOVER_DURATION_SECONDS,
    FINISH_VIDEO_OBSERVATION_TOOL_NAME,
    FlightSession,
    FlightStatusEvent,
    FlightTaskEnvelope,
    FlightTaskStep,
    OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
    START_VIDEO_OBSERVATION_TOOL_NAME,
    VQA_FLIGHT_TASK_ID,
    is_hover_command_text,
    parse_hover_duration_seconds,
    utc_now_iso,
)
from .ros_bridge import FlightRosBridge
from .exec_tools import EXEC_ANSWER_TOOL_NAME, is_exec_dispatchable_tool
from ..vision import VisionEvent, VisionService, is_background_vision_step

logger = logging.getLogger(__name__)
_RECENT_LOCATIONS_META_KEY = "recent_locations"
_LAST_RESOLVED_LOCATION_META_KEY = "last_resolved_location"
_MAX_RECENT_LOCATIONS = 5
_MAX_AUTO_REPLAN_PER_SESSION = 3
_RESERVED_TOOL_INPUT_KEYS = {"replan_instruction"}
_VISION_EVENT_HISTORY_META_KEY = "vision_event_history"
_MAX_VISION_EVENT_HISTORY = 20
_PLAN_HISTORY_MESSAGES_META_KEY = "plan_history_messages"
_MAX_PLAN_HISTORY_MESSAGES = 100
_PLAN_APPROVAL_DEMO_MODE_ENV = "COPAW_PLAN_APPROVAL_DEMO_MODE"
_VISION_TOOL_NAMES = {
    "vision_analyze",
    "analyze_current_camera",
    "capture_ros_mission",
    "summary_video",
}
_VISION_RESULT_TOOL_NAMES = _VISION_TOOL_NAMES | {
    FINISH_VIDEO_OBSERVATION_TOOL_NAME,
}
_TOOL_RESULT_DEBUG_LINE_PREFIXES = (
    "图片输入:",
    "视频输入:",
    "分析文件:",
    "总结文件:",
)
_MANUAL_RECORDING_META_KEY = "manual_recording"
_DEFAULT_MANUAL_RECORDING_FILENAME = "latest_manual_recording.mp4"
_DEFAULT_MANUAL_RECORDING_SUMMARY_INSTRUCTION = (
    "请简要总结这段第一视角飞行视频中的关键画面和事件，"
    "供后续视频问答复用；如果信息不足，请明确说明。"
)


async def generate_followup_execution_plan(**kwargs):
    """Lazy-import replanner to avoid package init cycles."""
    from ..app.runner.planning import generate_followup_execution_plan as _replanner

    return await _replanner(**kwargs)


class FlightService:
    """Manage chat-scoped flight sessions and ROS task dispatch."""

    def __init__(self) -> None:
        self._chat_manager: ChatManager | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = asyncio.Lock()
        self._sessions_by_chat: dict[str, FlightSession] = {}
        self._chat_id_by_session: dict[str, str] = {}
        self._manual_recordings_by_chat: dict[str, dict[str, object]] = {}
        self._published_navigation_paths_by_chat: dict[str, dict[str, object]] = {}
        self._pending_plan_navigation_paths_by_chat: dict[str, dict[str, object]] = {}
        self._pending_pre_navigation_route_advances_by_chat: dict[str, dict[str, object]] = {}
        self._static_map_cache_by_chat: dict[str, dict[str, object]] = {}  # 静态地图URL缓存
        self._ros_bridge = FlightRosBridge(self.handle_status_event_threadsafe)
        self._vision_service = VisionService(self.handle_vision_event_threadsafe)
        self._toolkit = Toolkit()
        # Keep flight-step tool execution aligned with CoPawAgent: toolkit
        # consumers may use a streaming interface and directly `async for`
        # over the registered callable. Therefore register the async-generator
        # adapters under the legacy/public tool names here.
        self._toolkit.register_tool_function(
            vision_analyze_stream,
            func_name="vision_analyze",
        )
        self._toolkit.register_tool_function(
            analyze_current_camera_stream,
            func_name="analyze_current_camera",
        )
        self._toolkit.register_tool_function(
            capture_ros_mission_stream,
            func_name="capture_ros_mission",
        )
        self._toolkit.register_tool_function(
            summary_video_stream,
            func_name="summary_video",
        )
        self._toolkit.register_tool_function(get_weather)
        self._toolkit.register_tool_function(amap_navigation)

    async def start(self, chat_manager: ChatManager) -> None:
        """Start the flight service, ROS bridge, and parallel vision runtime."""
        self._chat_manager = chat_manager
        self._loop = asyncio.get_running_loop()
        await self._ros_bridge.start_async(timeout=5.0)
        await self._vision_service.start()

    async def stop(self) -> None:
        """Stop ROS/vision background integrations."""
        await self._vision_service.stop()
        self._ros_bridge.stop()

    def topic_info(self) -> dict[str, object]:
        """Return configured ROS topics and parallel vision runtime info."""
        info = dict(self._ros_bridge.info())
        info["parallel_vision"] = self._vision_service.info()
        return info

    async def get_media_panel_snapshot(self, chat_id: str) -> dict[str, object]:
        """Return GPS/history/path data used by the WebUI media panel."""
        from ..rtk import get_rtk_subscriber

        subscriber = get_rtk_subscriber()
        current_gps = subscriber.get_current_snapshot()
        gps_history = subscriber.get_history_snapshot()
        history_mode = self._get_media_panel_history_mode()
        session = await self.get_session(chat_id)
        navigation_payload = self._extract_media_panel_navigation_payload(chat_id, session)
        # logger.info(f"navigation_payload: {navigation_payload}")

        video_payload = await self.get_manual_recording_snapshot(chat_id)

        # 生成高德静态地图URL
        static_map_url = None
        if self._is_amap_static_map_enabled():
            static_map_url = self._get_or_generate_static_map_url(
                chat_id=chat_id,
                current_gps=current_gps,
                navigation_payload=navigation_payload,
            )

        return {
            "panel_enabled": self._is_media_panel_enabled(),
            "coord_system": self._get_media_panel_coord_system(),
            "gps": {
                "current": current_gps,
                "history": gps_history,
                "history_mode": history_mode,
                "initialized": subscriber.is_initialized(),
                "topic": subscriber.topic_name,
            },
            "navigation": navigation_payload,
            "video": video_payload,
            "static_map_url": static_map_url,
        }

    @staticmethod
    def _manual_recording_session_id(chat_id: str) -> str:
        return f"manual_recording:{chat_id}"

    @staticmethod
    def _manual_recording_observation_key(chat_id: str) -> str:
        return f"manual_recording_{chat_id}"

    @staticmethod
    def _manual_recording_dir(chat_id: str) -> Path:
        return WORKING_DIR / "data" / "manual_recordings" / chat_id

    @classmethod
    def _manual_recording_path(cls, chat_id: str) -> Path:
        return cls._manual_recording_dir(chat_id) / _DEFAULT_MANUAL_RECORDING_FILENAME

    async def _load_persisted_manual_recording_snapshot(
        self,
        chat_id: str,
    ) -> dict[str, object] | None:
        if self._chat_manager is None:
            return None
        chat = await self._chat_manager.get_chat(chat_id)
        if chat is None or not isinstance(chat.meta, dict):
            return None
        payload = chat.meta.get(_MANUAL_RECORDING_META_KEY)
        return dict(payload) if isinstance(payload, dict) else None

    async def _persist_manual_recording_snapshot(
        self,
        chat_id: str,
        snapshot: dict[str, object],
    ) -> None:
        if self._chat_manager is None:
            return
        chat = await self._chat_manager.get_chat(chat_id)
        if chat is None:
            return
        chat.meta = dict(chat.meta or {})
        chat.meta[_MANUAL_RECORDING_META_KEY] = dict(snapshot)
        await self._chat_manager.update_chat(chat)

    async def get_manual_recording_snapshot(self, chat_id: str) -> dict[str, object]:
        """Return manual-recording status for one chat."""
        snapshot = self._manual_recordings_by_chat.get(chat_id)
        if snapshot is None:
            snapshot = await self._load_persisted_manual_recording_snapshot(chat_id)

        video_path = self._manual_recording_path(chat_id)
        exists = video_path.exists()
        payload = {
            "mode": "manual_recording",
            "status": "idle",
            "active": False,
            "save_dir": str(video_path.parent),
            "video_filename": video_path.name,
            "video_path": str(video_path),
            "file_exists": exists,
            "started_at": None,
            "stopped_at": None,
            "last_summary": "",
            "observation_key": self._manual_recording_observation_key(chat_id),
        }
        if isinstance(snapshot, dict):
            payload.update(snapshot)
        payload["video_path"] = str(video_path)
        payload["save_dir"] = str(video_path.parent)
        payload["video_filename"] = video_path.name
        payload["file_exists"] = exists
        payload["active"] = payload.get("status") == "recording"
        return payload

    async def start_manual_recording(
        self,
        chat_id: str,
        *,
        summary_instruction: str = "",
    ) -> dict[str, object]:
        """Start one chat-scoped manual recording session."""
        existing = await self.get_manual_recording_snapshot(chat_id)
        if existing.get("status") == "recording":
            raise RuntimeError("Manual recording is already in progress.")

        video_path = self._manual_recording_path(chat_id)
        video_path.parent.mkdir(parents=True, exist_ok=True)
        observation_key = self._manual_recording_observation_key(chat_id)
        session_id = self._manual_recording_session_id(chat_id)
        effective_summary_instruction = (
            summary_instruction.strip() or _DEFAULT_MANUAL_RECORDING_SUMMARY_INSTRUCTION
        )

        tool_input = self._normalize_observation_start_input(
            {
                "observation_key": observation_key,
                "summary_instruction": effective_summary_instruction,
                "save_dir": str(video_path.parent),
                "video_filename": video_path.name,
            }
        )
        step = SimpleNamespace(
            id=f"manual_recording_start_{chat_id}",
            title="手动视频录制",
            tool_name=START_VIDEO_OBSERVATION_TOOL_NAME,
        )
        job = await self._vision_service.start_background_job(
            chat_id=chat_id,
            flight_session_id=session_id,
            step=step,
            tool_input=tool_input,
        )
        snapshot = {
            "mode": "manual_recording",
            "status": "recording",
            "active": True,
            "job_id": job.id,
            "stop_policy": job.stop_policy,
            "save_dir": str(video_path.parent),
            "video_filename": video_path.name,
            "video_path": str(video_path),
            "file_exists": video_path.exists(),
            "summary_instruction": effective_summary_instruction,
            "observation_key": observation_key,
            "started_at": utc_now_iso(),
            "stopped_at": None,
            "last_summary": "",
        }
        self._manual_recordings_by_chat[chat_id] = snapshot
        await self._persist_manual_recording_snapshot(chat_id, snapshot)
        return await self.get_manual_recording_snapshot(chat_id)

    async def stop_manual_recording(self, chat_id: str) -> dict[str, object]:
        """Stop one chat-scoped manual recording session."""
        snapshot = await self.get_manual_recording_snapshot(chat_id)
        if snapshot.get("status") != "recording":
            raise RuntimeError("No active manual recording is running.")

        session_id = self._manual_recording_session_id(chat_id)
        observation_key = str(snapshot.get("observation_key") or "").strip() or None
        _job, summary = await self._vision_service.finish_observation(
            flight_session_id=session_id,
            observation_key=observation_key,
            reason="manual_recording_stop",
        )
        stopped_snapshot = {
            **snapshot,
            "status": "stopped",
            "active": False,
            "stopped_at": utc_now_iso(),
            "last_summary": summary,
        }
        self._manual_recordings_by_chat[chat_id] = stopped_snapshot
        await self._persist_manual_recording_snapshot(chat_id, stopped_snapshot)
        return await self.get_manual_recording_snapshot(chat_id)

    async def get_session(self, chat_id: str) -> FlightSession | None:
        """Return the current flight session for a chat, if any."""
        async with self._lock:
            return await self._get_session_locked(chat_id)

    @staticmethod
    def _is_media_panel_enabled() -> bool:
        raw = os.environ.get("ENABLE_MEDIA_PANEL", "false").strip().lower()
        return raw in {"true", "1", "yes"}

    @staticmethod
    def _is_plan_approval_demo_mode_enabled() -> bool:
        raw = os.environ.get(_PLAN_APPROVAL_DEMO_MODE_ENV, "false").strip().lower()
        return raw in {"true", "1", "yes", "y", "on"}

    @classmethod
    def _should_skip_demo_mode_vqa_failure(
        cls,
        step: FlightTaskStep,
        failure_message: str | None,
    ) -> bool:
        if step.task_id != VQA_FLIGHT_TASK_ID:
            return False
        if not cls._is_plan_approval_demo_mode_enabled():
            return False
        if (step.tool_name or "").strip().lower() not in _VISION_RESULT_TOOL_NAMES:
            return False

        normalized = (failure_message or "").strip()
        return (
            "没有从 topic " in normalized
            and "连接到任何发布者" in normalized
        )

    @staticmethod
    def _build_demo_mode_vqa_placeholder(step: FlightTaskStep) -> str:
        title = (step.title or step.string or "视觉问答").strip()
        return (
            f"演示模式：当前未连接实时相机画面，"
            f"已跳过“{title}”的视觉分析。"
        )
    
    @staticmethod
    def _get_media_panel_history_mode() -> str:
        raw = os.environ.get("MEDIA_PANEL_HISTORY_MODE", "live_only").strip().lower()
        if raw in {"live_only", "live", "new_only", "after_init"}:
            return "live_only"
        return "full"

    @staticmethod
    def _get_media_panel_coord_system() -> str:
        try:
            config = load_config()
            nav_cfg = getattr(getattr(config, "tools", None), "amap_navigation", None)
            coord_system = getattr(nav_cfg, "origin_coord_system", None)
            if isinstance(coord_system, str) and coord_system.strip():
                return coord_system.strip().lower()
        except Exception:  # pylint: disable=broad-except
            logger.debug("Failed to read media panel coord system from config", exc_info=True)
        return "gcj02"

    @staticmethod
    def _is_amap_static_map_enabled() -> bool:
        """检查是否启用高德静态地图。"""
        # 优先从环境变量读取
        raw = os.environ.get("USE_AMAP_STATIC_MAP", "").strip().lower()
        if raw in {"true", "1", "yes"}:
            return True
        if raw in {"false", "0", "no"}:
            return False

        # 回退到配置文件
        try:
            from ..config.utils import load_config
            config = load_config()
            amap_nav = getattr(config.tools, "amap_navigation", None)
            if amap_nav is not None:
                return bool(getattr(amap_nav, "use_static_map", False))
        except Exception:
            pass

        return False

    @staticmethod
    def _get_amap_key() -> str:
        """获取高德地图API Key。"""
        from ..agents.tools.amap_navigation import _get_amap_key
        return _get_amap_key()

    def _get_or_generate_static_map_url(
        self,
        chat_id: str,
        current_gps: dict | None,
        navigation_payload: dict,
    ) -> str | None:
        """获取或生成静态地图URL，只在首次初始化时生成一次。

        Args:
            chat_id: 聊天ID
            current_gps: 当前GPS位置
            navigation_payload: 导航路径数据（用于确定中心点）

        Returns:
            静态地图URL，如果无法生成则返回None
        """
        # 检查缓存，如果已有缓存直接返回
        cached = self._static_map_cache_by_chat.get(chat_id)
        if cached and isinstance(cached, dict):
            cached_url = cached.get("url")
            if cached_url:
                logger.debug(f"使用缓存的静态地图URL: chat_id={chat_id}")
                return cached_url

        # 首次生成静态地图URL
        logger.info(f"首次生成静态地图URL: chat_id={chat_id}")

        # 获取GPS历史（用于确定中心点）
        from ..rtk import get_rtk_subscriber
        subscriber = get_rtk_subscriber()
        gps_history = subscriber.get_history_snapshot()

        static_map_url = self._build_amap_static_map_url(
            current_gps=current_gps,
            gps_history=gps_history,
            navigation_payload=navigation_payload,
        )

        # 缓存URL（后续不再更新）
        if static_map_url:
            self._static_map_cache_by_chat[chat_id] = {
                "url": static_map_url,
            }

        return static_map_url

    def _build_amap_static_map_url(
        self,
        current_gps: dict | None,
        gps_history: list,
        navigation_payload: dict,
    ) -> str | None:
        """生成高德静态地图URL（仅底图+当前位置标记）。

        静态地图只显示底图和当前位置标记，历史轨迹和规划路径由前端在地图上层叠加绘制。

        Args:
            current_gps: 当前GPS位置
            gps_history: GPS历史轨迹（用于确定中心点）
            navigation_payload: 导航路径数据（用于确定中心点）

        Returns:
            静态地图URL，如果无法生成则返回None
        """
        try:
            amap_key = self._get_amap_key()
            if not amap_key:
                logger.warning("未配置AMAP_KEY，无法生成静态地图")
                return None

            # 确定地图中心点
            center_lng, center_lat = None, None

            # 优先使用当前位置作为中心点
            if current_gps and isinstance(current_gps, dict):
                lng = current_gps.get("lng")
                lat = current_gps.get("lat")
                if lng is not None and lat is not None:
                    center_lng, center_lat = lng, lat

            # 如果没有当前位置，使用历史轨迹的最后一个点
            if center_lng is None and gps_history and isinstance(gps_history, list):
                for point in reversed(gps_history):
                    if isinstance(point, dict):
                        lng = point.get("lng")
                        lat = point.get("lat")
                        if lng is not None and lat is not None:
                            center_lng, center_lat = lng, lat
                            break

            # 如果还是没有中心点，使用导航起点
            if center_lng is None and navigation_payload:
                origin = navigation_payload.get("origin")
                if origin and isinstance(origin, dict):
                    lng = origin.get("lng")
                    lat = origin.get("lat")
                    if lng is not None and lat is not None:
                        center_lng, center_lat = lng, lat

            # 如果仍然没有中心点，无法生成地图
            if center_lng is None or center_lat is None:
                logger.debug("无法确定地图中心点，跳过静态地图生成")
                return None

            # 构建URL参数（仅包含底图和当前位置标记）
            import urllib.parse
            params = {
                "location": f"{center_lat},{center_lng}",
                "zoom": "16",  # 默认缩放级别
                "size": "600*600",  # 正方形地图，适配悬浮面板
                "key": amap_key,
            }

            # 添加当前位置标记（红色A标记）
            if current_gps and isinstance(current_gps, dict):
                lng = current_gps.get("lng")
                lat = current_gps.get("lat")
                if lng is not None and lat is not None:
                    params["markers"] = f"mid,0xFF0000,A:{lat},{lng}"

            # 生成URL
            base_url = "https://restapi.amap.com/v3/staticmap"
            url = f"{base_url}?{urllib.parse.urlencode(params)}"
            logger.info(f"parm:{params}, 生成静态地图URL: {url}")
            return url

        except Exception as e:
            logger.error(f"生成静态地图URL失败: {e}", exc_info=True)
            return None

    def _extract_media_panel_navigation_payload(
        self,
        chat_id: str,
        session: FlightSession | None,
    ) -> dict[str, object]:
        empty_payload = {
            "active": False,
            "planned_path": [],
            "origin": None,
            "segments": [],
            "grid_size_m": 10.0,
        }
        pending_cache = self._pending_plan_navigation_paths_by_chat.get(chat_id)

        pending_preview = self._build_media_panel_navigation_payload_from_cache(pending_cache)
        if session is None:
            return pending_preview or empty_payload

        if session.status in {"finished", "failed", "cancelled"}:
            for step in reversed(session.steps):
                if step.task_id not in (3, 7):
                    continue
                published = self._published_navigation_paths_by_chat.get(chat_id)

                if (
                    isinstance(published, dict)
                    and published.get("session_id") == session.id
                    and published.get("step_id") == step.id
                ):
                    published_payload = self._build_media_panel_navigation_payload_from_cache(
                        published,
                    )
                    if published_payload is not None:
                        return published_payload
                break
            return pending_preview or empty_payload

        for step in session.steps:
            if step.task_id not in (3, 7) or step.status not in {"pending", "running", "done"}:
                continue
            logger.info(f"DEBUG: Processing navigation step: step_id={step.id}, status={step.status}, task_id={step.task_id}")
            published = self._published_navigation_paths_by_chat.get(chat_id)

            if (
                isinstance(published, dict)
                and published.get("session_id") == session.id
                and published.get("step_id") == step.id
            ):
                logger.info(f"DEBUG: Cache match check: session_id match={published.get('session_id') == session.id}, step_id match={published.get('step_id') == step.id}")
                published_payload = self._build_media_panel_navigation_payload_from_cache(
                    published,
                )
                if published_payload is not None:
                    return published_payload

            print(f"string: {step.string}")
            points = self._parse_navigation_points(step.string)
            segments = self._parse_navigation_segments(step.string)

            if points or segments:
                origin = None
                if points and len(points) > 0:
                    first_point = points[0]
                    if isinstance(first_point, dict):
                        origin = {
                            "lng": first_point.get("lng"),
                            "lat": first_point.get("lat"),
                        }
                result = {
                    "active": True,
                    "planned_path": points,
                    "origin": origin,
                    "segments": segments,
                    "grid_size_m": 10.0,
                }
                print(f"[MediaPanel] Returning navigation payload: origin={origin}")
                return result

        return pending_preview or empty_payload

    @staticmethod
    def _build_media_panel_navigation_payload_from_cache(
        cached: dict[str, object] | None,
    ) -> dict[str, object] | None:
        if not isinstance(cached, dict):
            return None
        points = cached.get("path")
        if not isinstance(points, list) or not points:
            return None
        segments = cached.get("segments")
        origin = cached.get("origin")
        return {
            "active": True,
            "planned_path": [
                dict(item) for item in points if isinstance(item, dict)
            ],
            "origin": dict(origin) if isinstance(origin, dict) else None,
            "segments": [
                dict(item) for item in segments if isinstance(item, dict)
            ] if isinstance(segments, list) else [],
            "grid_size_m": 10.0,
            "source": str(cached.get("source") or "navigation"),
        }

    def clear_pending_plan_navigation_preview(self, chat_id: str) -> None:
        self._pending_plan_navigation_paths_by_chat.pop(chat_id, None)
        self._static_map_cache_by_chat.pop(chat_id, None)

    async def prepare_pending_plan_navigation_preview(
        self,
        *,
        chat_id: str,
        pending_plan: object,
        navigation_mode: str = "indoor",
    ) -> dict[str, object] | None:
        """Resolve an outdoor pending-plan navigation step for the GPS panel."""
        if navigation_mode != "outdoor":
            self.clear_pending_plan_navigation_preview(chat_id)
            return None

        plan = getattr(pending_plan, "plan", None)
        steps = getattr(plan, "steps", None) or []
        approval_request_id = str(
            getattr(pending_plan, "approval_request_id", "") or "",
        )

        for candidate in steps:
            try:
                task_id = int(getattr(candidate, "task_id", DEFAULT_FLIGHT_TASK_ID))
            except (TypeError, ValueError):
                task_id = DEFAULT_FLIGHT_TASK_ID
            if task_id != OUTDOOR_NAVIGATION_FLIGHT_TASK_ID:
                continue

            prompt = str(
                getattr(candidate, "string", "")
                or getattr(candidate, "title", "")
                or "",
            ).strip()
            destination = str(getattr(candidate, "destination", "") or "").strip()
            if not prompt:
                prompt = destination
            if not prompt:
                continue

            preview_step = FlightTaskStep(
                task_id=OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
                string=prompt,
                title=str(getattr(candidate, "title", "") or "").strip() or None,
                destination=destination or None,
            )
            resolved_step = await self._resolve_outdoor_navigation_step(
                chat_id,
                approval_request_id or "pending_plan",
                preview_step,
            )
            path = self._parse_navigation_points(resolved_step.string)
            if not path:
                continue

            from ..rtk import get_rtk_subscriber

            segments = self._parse_navigation_segments(resolved_step.string)
            current_snapshot = get_rtk_subscriber().get_current_snapshot()
            cached = {
                "source": "pending_plan",
                "approval_request_id": approval_request_id,
                "step_id": preview_step.id,
                "path": [dict(item) for item in path],
                "segments": [dict(item) for item in segments],
                "origin": (
                    dict(current_snapshot)
                    if isinstance(current_snapshot, dict)
                    else None
                ),
            }
            self._pending_plan_navigation_paths_by_chat[chat_id] = cached
            self._static_map_cache_by_chat.pop(chat_id, None)
            logger.info(
                "Prepared pending outdoor navigation preview: chat_id=%s approval_request_id=%s points=%s",
                chat_id,
                approval_request_id,
                len(path),
            )
            return self._build_media_panel_navigation_payload_from_cache(cached)

        self.clear_pending_plan_navigation_preview(chat_id)
        return None

    def _remember_published_navigation_path(
        self,
        *,
        chat_id: str,
        session_id: str,
        step: FlightTaskStep,
    ) -> None:
        from ..rtk import get_rtk_subscriber

        if step.task_id not in (3, 7):
            return
        path = self._parse_navigation_points(step.string)
        segments = self._parse_navigation_segments(step.string)
        current_snapshot = get_rtk_subscriber().get_current_snapshot()
        if not path:
            path = []
        self._published_navigation_paths_by_chat[chat_id] = {
            "session_id": session_id,
            "step_id": step.id,
            "path": [dict(item) for item in path],
            "segments": [dict(item) for item in segments],
            "origin": dict(current_snapshot) if isinstance(current_snapshot, dict) else None,
        }

    def _clear_published_navigation_path(
        self,
        *,
        chat_id: str,
        session_id: str | None = None,
        step_id: str | None = None,
    ) -> None:
        cached = self._published_navigation_paths_by_chat.get(chat_id)
        if not isinstance(cached, dict):
            return
        if session_id is not None and cached.get("session_id") != session_id:
            return
        if step_id is not None and cached.get("step_id") != step_id:
            return
        self._published_navigation_paths_by_chat.pop(chat_id, None)
        # 同时清除静态地图缓存
        self._static_map_cache_by_chat.pop(chat_id, None)

    def _clear_pending_pre_navigation_route_advance(
        self,
        *,
        chat_id: str,
        session_id: str | None = None,
        step_id: str | None = None,
    ) -> None:
        cached = self._pending_pre_navigation_route_advances_by_chat.get(chat_id)
        if not isinstance(cached, dict):
            return
        if session_id is not None and cached.get("session_id") != session_id:
            return
        if step_id is not None and cached.get("step_id") != step_id:
            return
        self._pending_pre_navigation_route_advances_by_chat.pop(chat_id, None)

    def _advance_pre_navigation_route_after_publish(
        self,
        *,
        chat_id: str,
        session_id: str,
        step: FlightTaskStep,
    ) -> None:
        if step.task_id != 7:
            return
        cached = self._pending_pre_navigation_route_advances_by_chat.get(chat_id)
        if not isinstance(cached, dict):
            return
        if cached.get("session_id") != session_id or cached.get("step_id") != step.id:
            return

        try:
            from ..agents.tools.pre_navigation import mark_pre_navigation_route_published

            mark_pre_navigation_route_published(
                route_index=int(cached["route_index"]),
                file_path=(
                    str(cached["route_file"])
                    if cached.get("route_file") is not None
                    else None
                ),
            )
        except Exception:  # pylint: disable=broad-except
            logger.exception(
                "Failed to advance pre-navigation route after publish: chat=%s session=%s step=%s",
                chat_id,
                session_id,
                step.id,
            )
        finally:
            self._clear_pending_pre_navigation_route_advance(
                chat_id=chat_id,
                session_id=session_id,
                step_id=step.id,
            )

    def _parse_navigation_points(
        self,
        payload: str | None,
    ) -> list[dict[str, float]]:
        parsed = self._try_parse_navigation_result(str(payload or ""))
        if isinstance(parsed, dict):
            route = parsed.get("route")
            if isinstance(route, dict):
                route_points = self._normalize_navigation_points(route.get("points"))
                if route_points:
                    return route_points
                route_waypoints = self._normalize_navigation_points(route.get("waypoints"))
                if route_waypoints:
                    return route_waypoints
            parsed = parsed.get("waypoints")
        return self._normalize_navigation_points(parsed)

    @staticmethod
    def _normalize_navigation_points(
        parsed: object,
    ) -> list[dict[str, float]]:
        if not isinstance(parsed, list):
            return []
        points: list[dict[str, float]] = []
        for item in parsed:
            try:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    lng = float(item[0])
                    lat = float(item[1])
                elif isinstance(item, dict):
                    position = item.get("position")
                    if isinstance(position, (list, tuple)) and len(position) >= 2:
                        lng = float(position[0])
                        lat = float(position[1])
                    else:
                        lng = float(item.get("lng"))
                        lat = float(item.get("lat"))
                else:
                    continue
            except (TypeError, ValueError):
                continue
            points.append({"lng": lng, "lat": lat})
        return points

    def _parse_navigation_segments(
        self,
        payload: str | None,
    ) -> list[dict[str, float]]:
        parsed = self._try_parse_navigation_result(str(payload or ""))
        if isinstance(parsed, dict):
            parsed = parsed.get("waypoints")
        if not isinstance(parsed, list):
            return []

        segments: list[dict[str, float]] = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            try:
                bearing_deg = float(item.get("bearing"))
                distance_m = float(item.get("distance"))
            except (TypeError, ValueError):
                continue
            segments.append(
                {
                    "bearing_deg": bearing_deg,
                    "distance_m": distance_m,
                }
            )
        return segments

    async def create_session(
        self,
        chat_id: str,
        *,
        plan_approval_request_id: str | None = None,
        original_user_query: str | None = None,
        title: str,
        goal: str,
        steps: list[FlightTaskStep],
        auto_advance: bool = True,
        language: str = "zh",
        navigation_mode: str = "indoor",
    ) -> FlightSession:
        """Create or replace the active flight session for a chat."""
        session = FlightSession(
            chat_id=chat_id,
            plan_approval_request_id=plan_approval_request_id,
            original_user_query=original_user_query,
            title=title,
            goal=goal,
            steps=[step.model_copy(deep=True) for step in steps],
            auto_advance=auto_advance,
            language=language,
            navigation_mode=navigation_mode,
        )

        async with self._lock:
            await self._store_session_locked(chat_id, session)

        await self._push_chat_update(chat_id, f"Flight plan ready: {title}")
        return session

    def _publish_exec_request(self, envelope: FlightTaskEnvelope) -> str | None:
        """Return the dispatch failure detail, or None on a successful publish."""
        try:
            if self._ros_bridge.publish_task(envelope):
                return None
        except ValueError as exc:
            return f"Diff-Exec 请求无效: {exc}"
        return "ROS publish failed"

    async def cancel_session(self, chat_id: str) -> FlightSession:
        """Cancel the active session for a chat."""
        emergency_stop_envelope: FlightTaskEnvelope | None = None
        async with self._lock:
            session = await self._require_session_locked(chat_id)
            had_running_step = any(step.status == "running" for step in session.steps)
            session.status = "cancelled"
            session.updated_at = utc_now_iso()
            session.current_step_index = None
            session.last_event = "cancelled"
            for step in session.steps:
                if step.status == "running":
                    step.status = "fail"
                    step.finished_at = utc_now_iso()
                    step.detail = "Cancelled by user"
            await self._store_session_locked(chat_id, session)
            if had_running_step:
                emergency_stop_envelope = FlightTaskEnvelope(
                    flight_session_id=session.id,
                    chat_id=chat_id,
                    step_id=f"cancel_{uuid4().hex}",
                    task_id=DEFAULT_FLIGHT_TASK_ID,
                    string="急停",
                    title="紧急停止",
                    tool_name="emergency-stop",
                    tool_input={},
                )
            self._clear_published_navigation_path(
                chat_id=chat_id,
                session_id=session.id,
            )
            self._clear_pending_pre_navigation_route_advance(
                chat_id=chat_id,
                session_id=session.id,
            )

        if emergency_stop_envelope is not None:
            error = self._publish_exec_request(emergency_stop_envelope)
            if error:
                await self.ingest_status_event(
                    FlightStatusEvent(
                        flight_session_id=session.id,
                        chat_id=chat_id,
                        step_id=emergency_stop_envelope.step_id,
                        status="fail",
                        detail=f"急停请求发送失败: {error}",
                    ),
                )

        await self._vision_service.stop_jobs_for_session(
            session.id,
            reason="session_cancelled",
        )
        await self._push_chat_update(chat_id, f"Flight session cancelled: {session.title}")
        return session

    async def approve_session(self, chat_id: str) -> FlightSession:
        """Start executing the first pending step for a chat session."""
        next_step: FlightTaskStep | None = None
        session_snapshot: FlightSession

        async with self._lock:
            session = await self._require_session_locked(chat_id)
            if session.status == "finished":
                return session
            if (
                session.status == "executing"
                and session.current_step_index is not None
                and 0 <= session.current_step_index < len(session.steps)
                and session.steps[session.current_step_index].status == "running"
            ):
                return session
            next_step = self._prepare_next_step(session)
            await self._store_session_locked(chat_id, session)
            session_snapshot = session.model_copy(deep=True)

        if next_step is None:
            return session_snapshot
        return await self._dispatch_prepared_step(
            chat_id,
            session_snapshot.id,
            next_step,
        )

    async def ingest_status_event(
        self,
        event: FlightStatusEvent,
    ) -> FlightSession | None:
        """Apply a drone-side status event to the matching flight session."""
        raw_payload = event.raw_payload if isinstance(event.raw_payload, dict) else {}
        task_type = str(raw_payload.get("task_type") or "").strip().lower()
        # DiffExec publishes a per-prompt "origin" / "origin-update" process record that
        # carries the latest AgentPrompt.frame_id. These records are not action-finish
        # acknowledgements and must not advance CoPaw steps.
        if task_type in {"origin", "origin-update"}:
            logger.debug(
                "Ignoring origin flight status event: %s",
                event.model_dump(mode="json"),
            )
            return None

        next_step: FlightTaskStep | None = None
        notify_text: str | None = None
        resolved_chat_id: str | None = None
        resolved_session_id: str | None = None
        completed_non_tool_step = False
        session_terminal = False
        assistant_result_text: str | None = None

        async with self._lock:
            resolved = await self._resolve_session_locked(event)
            if resolved is None:
                logger.warning(
                    "Ignoring flight status event because no active session matched: %s",
                    event.model_dump(mode="json"),
                )
                return None

            chat_id, session = resolved
            if session.status == "cancelled" and (event.step_id or "").startswith("cancel_"):
                # The separate STOP acknowledgement never advances a cancelled plan.
                if event.status == "fail":
                    logger.error("Emergency stop failed for %s: %s", session.id, event.detail)
                    session.last_error = event.detail
                    await self._store_session_locked(chat_id, session)
                return session
            if session.status in {"cancelled", "finished", "failed"}:
                logger.info(
                    "Ignoring late flight status event for terminal session=%s status=%s event=%s",
                    session.id,
                    session.status,
                    event.status,
                )
                return session
       
            resolved_chat_id = chat_id
            resolved_session_id = session.id
            step_index = self._resolve_step_index(session, event)
            if step_index is None:
                logger.warning(
                    "Ignoring flight status event because no step matched: %s",
                    event.model_dump(mode="json"),
                )
                return session

            session.current_step_index = step_index
            step = session.steps[step_index]
            now = event.received_at or utc_now_iso()

            if event.status == "running":
                step.status = "running"
                step.started_at = step.started_at or now
                step.detail = event.detail
                session.status = "executing"
                notify_text = f"Step running: {step.title}"

            elif event.status == "done":
                step.status = "done"
                step.finished_at = now
                step.detail = event.detail
                completed_non_tool_step = step.tool_name is None
                if step.task_id in (3, 7):
                    self._clear_published_navigation_path(
                        chat_id=chat_id,
                        session_id=session.id,
                        step_id=step.id,
                    )
                    self._clear_pending_pre_navigation_route_advance(
                        chat_id=chat_id,
                        session_id=session.id,
                        step_id=step.id,
                    )
                notify_text = f"Step done: {step.title}"
                if session.auto_advance:
                    next_step = self._prepare_next_step(session)
                else:
                    session.current_step_index = None
                    session.status = (
                        "finished"
                        if all(s.status == "done" for s in session.steps)
                        else "draft"
                    )
                if next_step is None and all(s.status == "done" for s in session.steps):
                    session.status = "finished"
                    session.current_step_index = None

            else:
                step.status = "fail"
                step.finished_at = now
                step.detail = event.detail or "Execution failed"
                session.status = "failed"
                session.last_error = step.detail
                assistant_result_text = self._build_user_visible_step_failure(
                    step,
                    step.detail,
                )
                if step.task_id in (3, 7):
                    self._clear_published_navigation_path(
                        chat_id=chat_id,
                        session_id=session.id,
                        step_id=step.id,
                    )
                    self._clear_pending_pre_navigation_route_advance(
                        chat_id=chat_id,
                        session_id=session.id,
                        step_id=step.id,
                    )
                notify_text = f"Step failed: {step.title}"

            # When auto-advancing, the session is now running the next step, so
            # expose "running" as the latest session-level event.
            session.last_event = "running" if next_step is not None else event.status
            session.updated_at = now
            session_terminal = session.status in {"finished", "failed", "cancelled"}
            await self._store_session_locked(
                chat_id,
                session,
                location_snapshot=(
                    self._build_location_snapshot(step, recorded_at=now)
                    if event.status == "done"
                    else None
                ),
            )

        if notify_text and resolved_chat_id:
            await self._push_chat_update(resolved_chat_id, notify_text)
        if assistant_result_text and resolved_chat_id:
            await self._append_assistant_chat_message(
                resolved_chat_id,
                assistant_result_text,
                message_id=f"step_result_{event.step_id}",
            )

        if resolved_session_id is not None and completed_non_tool_step:
            await self._vision_service.stop_jobs_for_session(
                resolved_session_id,
                monitor_until="next_non_tool_step_done",
                reason="next_non_tool_step_done",
            )
        if resolved_session_id is not None and session_terminal:
            await self._vision_service.stop_jobs_for_session(
                resolved_session_id,
                reason="session_end",
            )

        if resolved_chat_id is None or resolved_session_id is None:
            return None
        if next_step is not None:
            return await self._dispatch_prepared_step(
                resolved_chat_id,
                resolved_session_id,
                next_step,
            )
        return await self.get_session(resolved_chat_id)

    def handle_status_event_threadsafe(self, event: FlightStatusEvent) -> None:
        """Schedule status processing from the ROS callback thread."""
        if self._loop is None:
            logger.warning("Ignoring flight status event before service startup")
            return
        asyncio.run_coroutine_threadsafe(
            self.ingest_status_event(event),
            self._loop,
        )

    def handle_vision_event_threadsafe(self, event: VisionEvent) -> None:
        """Schedule background vision result processing from worker callbacks."""
        if self._loop is None:
            logger.warning("Ignoring vision event before service startup")
            return
        asyncio.run_coroutine_threadsafe(
            self.ingest_vision_event(event),
            self._loop,
        )

    async def ingest_vision_event(self, event: VisionEvent) -> FlightSession | None:
        """Persist/publish one background vision event and optionally replan."""
        await self._persist_vision_event(event)

        update_text = self._format_vision_event_update(event)
        if update_text:
            await self._push_chat_update(event.chat_id, update_text)
        assistant_result_text = self._build_user_visible_vision_event_result(event)
        if assistant_result_text:
            await self._append_assistant_chat_message(
                event.chat_id,
                assistant_result_text,
                message_id=f"vision_result_{event.step_id}_{event.id}",
            )

        if event.status != "result" or not (event.replan_instruction or "").strip():
            return await self.get_session(event.chat_id)

        context = await self._prepare_background_replan_context(event)
        if context is None:
            return await self.get_session(event.chat_id)

        try:
            followup_plan = await generate_followup_execution_plan(
                original_user_query=context["original_user_query"],
                replan_instruction=context["replan_instruction"],
                tool_result=self._normalize_vision_event_result_for_replan(
                    event,
                ),
                completed_steps=context["completed_steps"],
                env_context=context["env_context"],
                max_steps=context["remaining_budget"],
                language=context.get("language", "zh"),
            )
        except Exception as exc:
            logger.exception(
                "Background vision replanning failed: chat=%s step=%s",
                event.chat_id,
                event.step_id,
            )
            await self._push_chat_update(
                event.chat_id,
                f"后台视觉结果已到达，但自动续规划失败：{exc}",
            )
            return await self.get_session(event.chat_id)

        followup_steps = [
            self._build_flight_step_from_plan_step(candidate)
            for candidate in followup_plan.steps
        ]
        return await self._apply_background_followup_steps(
            chat_id=event.chat_id,
            session_id=event.flight_session_id,
            step_id=event.step_id,
            followup_steps=followup_steps,
        )

    async def _persist_vision_event(self, event: VisionEvent) -> None:
        if self._chat_manager is None:
            return
        async with self._lock:
            chat = await self._chat_manager.get_chat(event.chat_id)
            if chat is None:
                return
            chat.meta = dict(chat.meta or {})
            history = chat.meta.get(_VISION_EVENT_HISTORY_META_KEY)
            records = (
                [item for item in history if isinstance(item, dict)]
                if isinstance(history, list)
                else []
            )
            records.append(event.model_dump(mode="json"))
            chat.meta[_VISION_EVENT_HISTORY_META_KEY] = records[-_MAX_VISION_EVENT_HISTORY:]
            await self._chat_manager.update_chat(chat)

    async def _append_assistant_chat_message(
        self,
        chat_id: str,
        text: str,
        *,
        message_id: str,
    ) -> None:
        normalized_text = (text or "").strip()
        if self._chat_manager is None or not normalized_text or not message_id:
            return

        from ..app.runner.planning import build_runtime_text_message

        async with self._lock:
            chat = await self._chat_manager.get_chat(chat_id)
            if chat is None:
                return

            chat.meta = dict(chat.meta or {})
            existing = chat.meta.get(_PLAN_HISTORY_MESSAGES_META_KEY)
            history = (
                [item for item in existing if isinstance(item, dict)]
                if isinstance(existing, list)
                else []
            )
            serialized_message = build_runtime_text_message(
                normalized_text,
                role="assistant",
                message_id=message_id,
            ).model_dump(mode="json")

            next_history: list[dict[str, object]] = []
            replaced = False
            for item in history:
                if item.get("id") == message_id:
                    if not replaced:
                        next_history.append(serialized_message)
                        replaced = True
                    continue
                next_history.append(item)
            if not replaced:
                next_history.append(serialized_message)

            chat.meta[_PLAN_HISTORY_MESSAGES_META_KEY] = next_history[
                -_MAX_PLAN_HISTORY_MESSAGES:
            ]
            await self._chat_manager.update_chat(chat)

    @staticmethod
    def _normalize_whitespace(value: str) -> str:
        return re.sub(r"\s+", " ", (value or "").strip()).strip()

    @classmethod
    def _strip_tool_result_debug_envelope(cls, detail: str) -> str:
        trimmed = (detail or "").strip()
        if not trimmed:
            return ""

        for marker in ("VLM 分析:", "VLM 总结:"):
            marker_index = trimmed.rfind(marker)
            if marker_index >= 0:
                return trimmed[marker_index + len(marker) :].strip()

        filtered_lines = [
            line
            for line in (segment.strip() for segment in trimmed.splitlines())
            if line
            and not any(
                line.startswith(prefix)
                for prefix in _TOOL_RESULT_DEBUG_LINE_PREFIXES
            )
            and not line.endswith("已完成。")
        ]
        return "\n".join(filtered_lines).strip() or trimmed

    @classmethod
    def _extract_binary_vision_answer(cls, detail: str) -> str | None:
        first_line = cls._normalize_whitespace(
            ((detail or "").splitlines()[0] if detail else detail) or ""
        )
        if not first_line:
            return None

        if first_line in {"是", "有", "存在", "已关闭", "关闭"}:
            return "yes"
        if first_line in {"否", "没有", "不存在", "未关闭", "没关闭"}:
            return "no"

        lowered = first_line.lower()
        if lowered in {"yes", "true"}:
            return "yes"
        if lowered in {"no", "false"}:
            return "no"
        return None

    @classmethod
    def _extract_question_object_name(cls, prompt: str) -> str:
        patterns = (
            r"(?:有没有|有无|是否有|是否存在|存在不存在)(.+?)(?:[，。；;！!？?\n]|$)",
            r"(.+?)是否存在(.+?)(?:[，。；;！!？?\n]|$)",
            r"(.+?)是否有(.+?)(?:[，。；;！!？?\n]|$)",
        )
        for pattern in patterns:
            match = re.search(pattern, prompt)
            if not match:
                continue
            candidate = match.group(match.lastindex or 1)
            normalized = cls._sanitize_question_object(candidate)
            if normalized:
                return normalized
        return ""

    @staticmethod
    def _object_aliases_for_binary_answer(object_name: str) -> tuple[str, ...]:
        normalized = (object_name or "").strip().lower()
        if not normalized:
            return ()
        if normalized in {"车", "车辆", "汽车"}:
            return (
                "车",
                "车辆",
                "汽车",
                "轿车",
                "卡车",
                "货车",
                "客车",
                "公交车",
                "SUV",
                "suv",
            )
        return (object_name,)

    @classmethod
    def _infer_binary_vision_answer(
        cls,
        prompt_candidates: list[str],
        answer_text: str,
    ) -> str | None:
        normalized_answer = cls._normalize_whitespace(
            cls._strip_tool_result_debug_envelope(answer_text),
        )
        if not normalized_answer:
            return None

        sanitized_candidates = [
            cls._sanitize_question_text(candidate)
            for candidate in prompt_candidates
            if candidate
        ]
        for prompt in sanitized_candidates:
            object_name = cls._extract_question_object_name(prompt)
            aliases = cls._object_aliases_for_binary_answer(object_name)
            if not aliases:
                continue

            alias_pattern = "|".join(
                re.escape(alias) for alias in aliases if alias
            )
            if not alias_pattern:
                continue

            affirmative = any(
                re.search(pattern, normalized_answer, re.IGNORECASE)
                for pattern in (
                    rf"(?<!没)(?<!未)(?<!不)(?:有|存在|出现|停着|停放着|停放有).{{0,24}}(?:{alias_pattern})",
                    rf"(?<!没有)(?<!没)(?<!未)(?:发现|看到|看见|观察到|识别到|检测到).{{0,24}}(?:{alias_pattern})",
                    rf"(?:{alias_pattern}).{{0,16}}(?:存在|出现|可见|停着|停放|在画面中|在图像中)",
                    rf"[一二三四五六七八九十两\d]+(?:辆|台|部|个)?[^\n，。；;！!？?]{{0,12}}(?:{alias_pattern})",
                )
            )
            negative = any(
                re.search(pattern, normalized_answer, re.IGNORECASE)
                for pattern in (
                    rf"(?:没有|没看到|未看到|未发现|不存在|无).{{0,24}}(?:{alias_pattern})",
                    rf"(?:{alias_pattern}).{{0,12}}(?:不存在|未出现|未发现)",
                )
            )

            if affirmative and negative:
                return "yes"
            if affirmative:
                return "yes"
            if negative:
                return "no"

        return None

    @classmethod
    def _sanitize_question_text(cls, value: str) -> str:
        normalized = cls._normalize_whitespace(value)
        if not normalized:
            return ""

        for marker in ("用户问题：", "用户问题:", "User question:", "User question："):
            marker_index = normalized.rfind(marker)
            if marker_index >= 0:
                normalized = normalized[marker_index + len(marker) :].strip()
                break
        normalized = re.split(
            r"(?:补充回答要求|Additional answer requirements)[:：]",
            normalized,
            maxsplit=1,
        )[0].strip()
        normalized = re.sub(
            r"[，。；;！!？?]\s*(?:只|仅)回答.*$",
            "",
            normalized,
        )
        normalized = re.sub(
            r"[，。；;！!？?]\s*如果无法确认.*$",
            "",
            normalized,
        )
        normalized = re.sub(
            r"^(?:请|请你|麻烦你|请帮我|帮我)\s*",
            "",
            normalized,
        )
        normalized = re.sub(
            r"^(?:判断|确认|看下|看看|观察|分析|检查|读取|识别)\s*",
            "",
            normalized,
        )
        return cls._normalize_whitespace(normalized)

    @classmethod
    def _is_front_scene_question(cls, value: str) -> bool:
        normalized = cls._sanitize_question_text(value)
        return bool(re.search(r"(?:面前|前面|前方|正前方)", normalized))

    @classmethod
    def _sanitize_question_subject(cls, value: str) -> str:
        normalized = cls._sanitize_question_text(value)
        normalized = re.sub(r"^(?:当前|现在)?(?:无人机)?(?:的)?", "", normalized)
        return cls._normalize_whitespace(normalized)

    @classmethod
    def _sanitize_question_object(cls, value: str) -> str:
        normalized = cls._sanitize_question_text(value)
        normalized = re.sub(r"^(?:有|存在)", "", normalized)
        return cls._normalize_whitespace(normalized)

    @classmethod
    def _summarize_binary_vision_answer(
        cls,
        prompt_candidates: list[str],
        answer_text: str,
    ) -> str | None:
        answer = cls._extract_binary_vision_answer(answer_text)
        if answer is None:
            answer = cls._infer_binary_vision_answer(
                prompt_candidates,
                answer_text,
            )
        if answer is None:
            return None

        sanitized_candidates = [
            cls._sanitize_question_text(candidate)
            for candidate in prompt_candidates
            if candidate
        ]

        for prompt in sanitized_candidates:
            if cls._is_front_scene_question(prompt) and re.search(
                r"(树木|树)",
                prompt,
            ):
                object_name = "树木" if "树木" in prompt else "树"
                return (
                    f"我的面前有{object_name}"
                    if answer == "yes"
                    else f"我的面前没有{object_name}"
                )

            direct_has_match = re.search(
                r"(?:有没有|有无|是否有|是否存在|存在不存在)(.+)",
                prompt,
            )
            if direct_has_match:
                object_name = cls._sanitize_question_object(
                    direct_has_match.group(1),
                )
                if object_name:
                    if cls._is_front_scene_question(prompt):
                        return (
                            f"我的面前有{object_name}"
                            if answer == "yes"
                            else f"我的面前没有{object_name}"
                        )
                    return (
                        f"有{object_name}"
                        if answer == "yes"
                        else f"没有{object_name}"
                    )

            closed_match = re.search(r"(.+?)是否关闭", prompt)
            if closed_match:
                subject = cls._sanitize_question_subject(closed_match.group(1))
                if subject:
                    return f"{subject}已关闭" if answer == "yes" else f"{subject}未关闭"

            exists_match = re.search(r"(.+?)是否存在(.+)", prompt)
            if exists_match:
                subject = cls._sanitize_question_subject(exists_match.group(1))
                object_name = cls._sanitize_question_object(exists_match.group(2))
                if object_name:
                    if cls._is_front_scene_question(subject):
                        return (
                            f"我的面前有{object_name}"
                            if answer == "yes"
                            else f"我的面前没有{object_name}"
                        )
                    if subject:
                        return (
                            f"{subject}存在{object_name}"
                            if answer == "yes"
                            else f"{subject}不存在{object_name}"
                        )
                    return f"存在{object_name}" if answer == "yes" else f"不存在{object_name}"

            has_match = re.search(r"(.+?)是否有(.+)", prompt)
            if has_match:
                subject = cls._sanitize_question_subject(has_match.group(1))
                object_name = cls._sanitize_question_object(has_match.group(2))
                if object_name:
                    if cls._is_front_scene_question(subject):
                        return (
                            f"我的面前有{object_name}"
                            if answer == "yes"
                            else f"我的面前没有{object_name}"
                        )
                    if subject:
                        return (
                            f"{subject}有{object_name}"
                            if answer == "yes"
                            else f"{subject}没有{object_name}"
                        )
                    return f"有{object_name}" if answer == "yes" else f"没有{object_name}"

        return None

    @classmethod
    def _build_user_visible_vision_result(
        cls,
        detail: str,
        *,
        prompt_candidates: list[str],
    ) -> str | None:
        cleaned_detail = cls._strip_tool_result_debug_envelope(detail)
        if not cleaned_detail:
            return None
        return (
            cls._summarize_binary_vision_answer(prompt_candidates, cleaned_detail)
            or cleaned_detail
        )

    @classmethod
    def _build_user_visible_tool_result(
        cls,
        step: FlightTaskStep,
        detail: str,
    ) -> str | None:
        tool_name = (step.tool_name or "").strip().lower()
        cleaned_detail = (detail or "").strip()
        if not cleaned_detail or not tool_name:
            return None

        if tool_name in _VISION_RESULT_TOOL_NAMES:
            tool_input = dict(step.tool_input or {})
            return cls._build_user_visible_vision_result(
                cleaned_detail,
                prompt_candidates=[
                    str(tool_input.get("summary_instruction") or "").strip(),
                    (step.title or "").strip(),
                    (step.string or "").strip(),
                ],
            )
        if tool_name == "get_weather":
            return cleaned_detail
        return None

    @classmethod
    def _build_user_visible_step_failure(
        cls,
        step: FlightTaskStep,
        detail: str,
    ) -> str | None:
        cleaned_detail = cls._normalize_whitespace(
            cls._strip_tool_result_debug_envelope(detail),
        )
        if not cleaned_detail:
            return None

        step_title = cls._normalize_whitespace(
            step.title or step.string or "当前步骤",
        )
        return f"步骤“{step_title}”执行失败：{cleaned_detail}"

    @classmethod
    def _normalize_tool_result_for_replan(
        cls,
        step: FlightTaskStep,
        detail: str,
    ) -> str:
        cleaned_detail = (detail or "").strip()
        if not cleaned_detail:
            return ""

        tool_name = (step.tool_name or "").strip().lower()
        if tool_name not in _VISION_RESULT_TOOL_NAMES:
            return cleaned_detail
        if cls._extract_binary_vision_answer(cleaned_detail) is not None:
            return cleaned_detail

        normalized = cls._build_user_visible_tool_result(step, cleaned_detail)
        return normalized or cleaned_detail

    @classmethod
    def _build_user_visible_vision_event_result(
        cls,
        event: VisionEvent,
    ) -> str | None:
        if event.status != "result":
            return None

        payload = dict(event.payload or {})
        tool_input = payload.get("tool_input")
        normalized_tool_input = (
            dict(tool_input)
            if isinstance(tool_input, dict)
            else {}
        )
        detail = (event.summary or event.detail or "").strip()
        if not detail:
            return None

        return cls._build_user_visible_vision_result(
            detail,
            prompt_candidates=[
                str(normalized_tool_input.get("summary_instruction") or "").strip(),
                (event.title or "").strip(),
            ],
        )

    @classmethod
    def _normalize_vision_event_result_for_replan(
        cls,
        event: VisionEvent,
    ) -> str:
        detail = (event.summary or event.detail or "").strip()
        if not detail:
            return ""
        if cls._extract_binary_vision_answer(detail) is not None:
            return detail

        normalized = cls._build_user_visible_vision_event_result(event)
        return normalized or detail

    @staticmethod
    def _format_vision_event_update(event: VisionEvent) -> str | None:
        if event.status == "started":
            return None
        if event.status == "result":
            title = event.title or "后台视觉任务"
            summary = (event.summary or event.detail or "").strip()
            if summary:
                return f"后台视觉分析完成：{title}\n{summary}"
            return f"后台视觉分析完成：{title}"
        if event.status == "error":
            detail = (event.detail or event.summary or "未知错误").strip()
            return f"后台视觉任务失败：{event.title}\n{detail}"
        if event.status == "stopped":
            return f"后台视觉任务已停止：{event.title}"
        return None

    async def _prepare_background_replan_context(
        self,
        event: VisionEvent,
    ) -> dict[str, object] | None:
        if self._chat_manager is None:
            return None

        async with self._lock:
            resolved = await self._resolve_step_identity_locked(
                chat_id=event.chat_id,
                session_id=event.flight_session_id,
                step_id=event.step_id,
            )
            if resolved is None:
                return None

            resolved_chat_id, session, _ = resolved
            if session.status in {"finished", "failed", "cancelled"}:
                return None
            if session.auto_replan_count >= _MAX_AUTO_REPLAN_PER_SESSION:
                return None

            chat = await self._chat_manager.get_chat(resolved_chat_id)
            if chat is None:
                return None

            running_cfg = getattr(getattr(load_config(), "agents", None), "running", None)
            configured_max_steps = int(getattr(running_cfg, "plan_max_steps", 5) or 5)
            configured_max_steps = max(configured_max_steps, 1)

            anchor_index = max(
                (idx for idx, candidate in enumerate(session.steps) if candidate.status != "pending"),
                default=-1,
            )
            completed_steps = [
                candidate.model_copy(deep=True)
                for candidate in session.steps[: anchor_index + 1]
            ]
            remaining_budget = max(1, configured_max_steps - len(completed_steps))

            return {
                "chat_id": resolved_chat_id,
                "session_id": session.id,
                "step_id": event.step_id,
                "original_user_query": (session.original_user_query or session.goal or "").strip(),
                "replan_instruction": (event.replan_instruction or "").strip(),
                "completed_steps": completed_steps,
                "remaining_budget": remaining_budget,
                "language": session.language,
                "env_context": build_env_context(
                    session_id=chat.session_id,
                    user_id=chat.user_id,
                    channel=chat.channel,
                    working_dir=str(WORKING_DIR),
                ),
            }

    async def _apply_background_followup_steps(
        self,
        *,
        chat_id: str,
        session_id: str,
        step_id: str,
        followup_steps: list[FlightTaskStep],
    ) -> FlightSession | None:
        next_step: FlightTaskStep | None = None
        resolved_chat_id: str | None = None
        resolved_session_id: str | None = None

        async with self._lock:
            resolved = await self._resolve_step_identity_locked(
                chat_id=chat_id,
                session_id=session_id,
                step_id=step_id,
            )
            if resolved is None:
                return None

            resolved_chat_id, session, _ = resolved
            if session.status in {"finished", "failed", "cancelled"}:
                return session
            if session.auto_replan_count >= _MAX_AUTO_REPLAN_PER_SESSION:
                return session

            anchor_index = max(
                (idx for idx, candidate in enumerate(session.steps) if candidate.status != "pending"),
                default=-1,
            )
            session.steps = session.steps[: anchor_index + 1] + [
                candidate.model_copy(deep=True) for candidate in followup_steps
            ]
            session.auto_replan_count += 1
            resolved_session_id = session.id

            if session.current_step_index is None and followup_steps and session.auto_advance:
                next_step = self._prepare_next_step(session)
            elif not followup_steps and all(candidate.status == "done" for candidate in session.steps):
                session.status = "finished"
                session.current_step_index = None

            session.updated_at = utc_now_iso()
            await self._store_session_locked(resolved_chat_id, session)

        if resolved_chat_id is not None:
            await self._push_chat_update(
                resolved_chat_id,
                "后台视觉结果已到达，剩余步骤已根据结果自动重规划。",
            )

        if resolved_chat_id is None or resolved_session_id is None:
            return None
        if next_step is not None:
            return await self._dispatch_prepared_step(
                resolved_chat_id,
                resolved_session_id,
                next_step,
            )
        return await self.get_session(resolved_chat_id)

    async def _get_session_locked(self, chat_id: str) -> FlightSession | None:
        session = self._sessions_by_chat.get(chat_id)
        if session is not None:
            return session

        if self._chat_manager is None:
            return None
        chat = await self._chat_manager.get_chat(chat_id)
        if chat is None or not isinstance(getattr(chat, "meta", None), dict):
            return None
        raw = chat.meta.get("flight_session")
        if not raw:
            return None
        try:
            session = FlightSession.model_validate(raw)
        except Exception:
            logger.warning("Invalid flight_session payload found in chat meta")
            return None
        self._sessions_by_chat[chat_id] = session
        self._chat_id_by_session[session.id] = chat_id
        return session

    async def _require_session_locked(self, chat_id: str) -> FlightSession:
        session = await self._get_session_locked(chat_id)
        if session is None:
            raise ValueError(f"No flight session found for chat {chat_id}")
        return session

    async def _store_session_locked(
        self,
        chat_id: str,
        session: FlightSession,
        *,
        location_snapshot: dict[str, str] | None = None,
    ) -> None:
        if self._chat_manager is None:
            raise RuntimeError("Flight service is not attached to a chat manager")
        chat = await self._chat_manager.get_chat(chat_id)
        if chat is None:
            raise ValueError(f"Chat not found: {chat_id}")
        session.updated_at = utc_now_iso()
        self._sessions_by_chat[chat_id] = session
        self._chat_id_by_session[session.id] = chat_id
        chat.meta = dict(chat.meta or {})
        chat.meta["flight_session"] = session.model_dump(mode="json")
        if location_snapshot is not None:
            recent_locations = chat.meta.get(_RECENT_LOCATIONS_META_KEY)
            history = (
                [item for item in recent_locations if isinstance(item, dict)]
                if isinstance(recent_locations, list)
                else []
            )
            history.append(location_snapshot)
            chat.meta[_RECENT_LOCATIONS_META_KEY] = history[-_MAX_RECENT_LOCATIONS:]
            chat.meta[_LAST_RESOLVED_LOCATION_META_KEY] = location_snapshot
        await self._chat_manager.update_chat(chat)

    async def _resolve_session_locked(
        self,
        event: FlightStatusEvent,
    ) -> tuple[str, FlightSession] | None:
        if event.chat_id:
            session = await self._get_session_locked(event.chat_id)
            if event.flight_session_id and (session is None or session.id != event.flight_session_id):
                return None
            if session is not None:
                return event.chat_id, session

        if event.flight_session_id:
            chat_id = self._chat_id_by_session.get(event.flight_session_id)
            if chat_id:
                session = await self._get_session_locked(chat_id)
                if session is not None:
                    return chat_id, session

        executing = [
            (chat_id, session)
            for chat_id, session in self._sessions_by_chat.items()
            if session.status == "executing"
        ]
        if len(executing) == 1:
            return executing[0]
        return None

    async def _resolve_step_identity_locked(
        self,
        *,
        chat_id: str,
        session_id: str,
        step_id: str,
    ) -> tuple[str, FlightSession, int] | None:
        session = await self._get_session_locked(chat_id)
        resolved_chat_id = chat_id

        if session is None or session.id != session_id:
            mapped_chat_id = self._chat_id_by_session.get(session_id)
            if not mapped_chat_id:
                return None
            session = await self._get_session_locked(mapped_chat_id)
            if session is None or session.id != session_id:
                return None
            resolved_chat_id = mapped_chat_id

        for idx, step in enumerate(session.steps):
            if step.id == step_id:
                return resolved_chat_id, session, idx
        return None

    def _resolve_step_index(
        self,
        session: FlightSession,
        event: FlightStatusEvent,
    ) -> int | None:
        if event.step_id:
            for idx, step in enumerate(session.steps):
                if step.id == event.step_id:
                    return idx
            return None

        if session.current_step_index is not None:
            return session.current_step_index

        for idx, step in enumerate(session.steps):
            if step.status == "running":
                return idx
        return None

    def _prepare_next_step(
        self,
        session: FlightSession,
    ) -> FlightTaskStep | None:
        next_index = self._find_next_pending_step_index(session)
        if next_index is None:
            session.current_step_index = None
            session.status = "finished"
            logger.info(
                "Flight session reached terminal state with no pending steps: chat_id=%s session_id=%s total_steps=%s",
                session.chat_id,
                session.id,
                len(session.steps),
            )
            return None

        step = session.steps[next_index]
        now = utc_now_iso()
        step.status = "running"
        step.started_at = step.started_at or now
        step.detail = None
        session.current_step_index = next_index
        session.status = "executing"
        session.last_error = None
        session.last_event = "running"
        logger.info(
            "Prepared next flight step: chat_id=%s session_id=%s step_index=%s step_id=%s title=%s task_id=%s string=%s",
            session.chat_id,
            session.id,
            next_index,
            step.id,
            step.title or step.string,
            step.task_id,
            step.string,
        )
        return step

    @staticmethod
    def _build_location_snapshot(
        step: FlightTaskStep,
        *,
        recorded_at: str,
    ) -> dict[str, str] | None:
        if step.tool_name:
            return None

        command = (step.string or "").strip()
        if not command:
            return None

        lowered = command.lower()
        if lowered.startswith("reach "):
            pass
        elif lowered == "return to origin":
            pass
        elif lowered.startswith("return to ") and lowered != "return to previous location":
            pass
        else:
            return None

        title = (step.title or command).strip() or command
        return {
            "title": title,
            "command": command,
            "location_text": FlightService._derive_location_text(title, command),
            "step_id": step.id,
            "recorded_at": recorded_at,
        }

    @staticmethod
    def _derive_location_text(title: str, command: str) -> str:
        normalized = (title or "").strip()
        for prefix in ("飞到", "返回到", "回到", "前往", "导航到", "到达", "飞往"):
            if normalized.startswith(prefix) and len(normalized) > len(prefix):
                normalized = normalized[len(prefix):].strip()
                break
        return normalized or command

    @staticmethod
    def _extract_tool_response_text(tool_response: object) -> str | None:
        content = getattr(tool_response, "content", None)
        if isinstance(content, str):
            return content.strip() or None
        if not content:
            return None

        for content_block in content:
            if isinstance(content_block, str):
                text = content_block
            elif isinstance(content_block, dict):
                text = content_block.get("text")
            else:
                text = getattr(content_block, "text", None)
                if text is None and hasattr(content_block, "get"):
                    text = content_block.get("text")
            if isinstance(text, str) and text.strip():
                return text
        return None

    @staticmethod
    def _contains_cjk_text(text: str | None) -> bool:
        return bool(re.search(r"[\u4e00-\u9fff]", text or ""))

    @staticmethod
    def _looks_like_navigation_waypoint_json(text: str | None) -> bool:
        prompt_text = (text or "").strip()
        if not prompt_text:
            return False
        try:
            parsed = json.loads(prompt_text)
        except (json.JSONDecodeError, TypeError):
            return False
        if not isinstance(parsed, list) or not parsed:
            return False
        first_item = parsed[0]
        return isinstance(first_item, dict) and all(
            key in first_item for key in ("position", "bearing", "distance")
        )

    @classmethod
    def _select_outdoor_navigation_prompt(cls, step: FlightTaskStep) -> str:
        primary = (step.string or "").strip()
        if cls._looks_like_navigation_waypoint_json(primary):
            return primary
        title = (step.title or "").strip()
        if title and cls._contains_cjk_text(title) and not cls._contains_cjk_text(primary):
            return title
        return primary or title

    async def _resolve_outdoor_navigation_step(
        self,
        chat_id: str,
        session_id: str,
        step: FlightTaskStep,
    ) -> FlightTaskStep:
        """解析户外导航步骤，将文本描述转换为JSON航点数据。

        如果step.string已经是JSON格式的航点数据，直接返回。
        否则调用amap_navigation工具获取航点数据并转换为ROS格式。
        """
        from ..agents.tools.amap_navigation import convert_navigation_result_to_ros_prompt

        # 检查是否已经是JSON格式
        prompt_text = self._select_outdoor_navigation_prompt(step)
        if not prompt_text:
            logger.warning(
                "Outdoor navigation step has empty string: chat_id=%s session_id=%s step_id=%s",
                chat_id,
                session_id,
                step.id,
            )
            return step

        # 尝试解析为JSON，如果成功且包含position/bearing/distance，说明已经是航点格式
        if self._looks_like_navigation_waypoint_json(prompt_text):
            logger.info(
                "Outdoor navigation step already has waypoint JSON: chat_id=%s step_id=%s",
                chat_id,
                step.id,
            )
            return step

        destination = str(getattr(step, "destination", "") or "").strip()
        if not destination:
            logger.warning(
                "Outdoor navigation step missing destination: chat_id=%s session_id=%s step_id=%s prompt=%s",
                chat_id,
                session_id,
                step.id,
                prompt_text,
            )
            return step

        logger.info(
            "Resolving outdoor navigation step via amap_navigation: chat_id=%s step_id=%s original=%s destination=%s",
            chat_id,
            step.id,
            prompt_text,
            destination,
        )

        try:
            # 调用amap_navigation工具
            tool_response = await amap_navigation(destination=destination)
            logger.info(f"导航结果： {tool_response}"
                        )
            # 提取工具返回的JSON结果
            if not tool_response or not tool_response.content:
                raise ValueError("amap_navigation returned empty response")

            result_text = self._extract_tool_response_text(tool_response)
            if not result_text:
                raise ValueError("amap_navigation response has no text content")

            # 解析导航结果
            navigation_result = self._try_parse_navigation_result(result_text)
            if not isinstance(navigation_result, dict):
                raise ValueError("amap_navigation response is not navigation JSON")

            # 读取配置：是否启用矢量累加
            from ..agents.tools.amap_navigation import _get_navigation_config
            nav_config = _get_navigation_config()
            merge_first_offset = nav_config.get("merge_first_segment_offset", False)

            # 转换为ROS格式的航点JSON字符串
            ros_prompt = convert_navigation_result_to_ros_prompt(
                navigation_result,
                merge_first_offset=merge_first_offset
            )

            logger.info(
                "Successfully resolved outdoor navigation waypoints: chat_id=%s step_id=%s waypoints_count=%s",
                chat_id,
                step.id,
                len(json.loads(ros_prompt)) if ros_prompt else 0,
            )

            # 创建新的步骤，替换string为航点JSON
            resolved_step = FlightTaskStep(
                id=step.id,
                task_id=step.task_id,
                string=ros_prompt,
                title=step.title,
                destination=step.destination,
                tool_name=step.tool_name,
                tool_input=step.tool_input,
                replan_instruction=step.replan_instruction,
                status=step.status,
                detail=step.detail,
                started_at=step.started_at,
                finished_at=step.finished_at,
            )

            return resolved_step

        except Exception as exc:
            logger.exception(
                "Failed to resolve outdoor navigation step: chat_id=%s step_id=%s destination=%s error=%s",
                chat_id,
                step.id,
                prompt_text,
                str(exc),
            )
            return step

    @staticmethod
    def _build_envelope(
        session_id: str,
        chat_id: str,
        step: FlightTaskStep,
    ) -> FlightTaskEnvelope:
        return FlightTaskEnvelope(
            flight_session_id=session_id,
            chat_id=chat_id,
            step_id=step.id,
            task_id=step.task_id,
            string=step.string,
            title=step.title or step.string,
            tool_name=step.tool_name,
            tool_input=dict(step.tool_input or {}),
        )

    @staticmethod
    def _is_local_hover_step(step: FlightTaskStep) -> bool:
        return is_hover_command_text(step.string) or is_hover_command_text(step.title)

    @staticmethod
    def _is_non_executable_condition_step(step: FlightTaskStep) -> bool:
        text = re.sub(r"\s+", " ", ((step.string or step.title or "")).strip())
        if not text:
            return False
        lowered = text.lower()
        if lowered.startswith("if ") and (" else " in lowered or " terminate" in lowered):
            return True
        if text.startswith("如果") and ("否则" in text or "终止" in text):
            return True
        return False

    @staticmethod
    def _format_hover_duration_seconds(duration_seconds: float) -> str:
        return str(int(duration_seconds)) if float(duration_seconds).is_integer() else f"{duration_seconds:g}"

    async def _execute_local_hover_step(
        self,
        chat_id: str,
        session_id: str,
        step: FlightTaskStep,
    ) -> FlightSession:
        duration_seconds = (
            parse_hover_duration_seconds(step.string)
            or parse_hover_duration_seconds(step.title)
            or DEFAULT_HOVER_DURATION_SECONDS
        )
        logger.info(
            "Starting local hover wait: chat_id=%s session_id=%s step_id=%s title=%s duration_seconds=%s",
            chat_id,
            session_id,
            step.id,
            step.title or step.string,
            self._format_hover_duration_seconds(duration_seconds),
        )
        await asyncio.sleep(duration_seconds)
        logger.info(
            "Local hover wait elapsed: chat_id=%s session_id=%s step_id=%s duration_seconds=%s",
            chat_id,
            session_id,
            step.id,
            self._format_hover_duration_seconds(duration_seconds),
        )

        current = await self.get_session(chat_id)
        if current is None:
            raise ValueError(f"No flight session found for chat {chat_id}")
        if current.id != session_id or current.status != "executing":
            logger.info(
                "Skipping local hover completion because session changed: chat_id=%s expected_session_id=%s actual_session_id=%s actual_status=%s step_id=%s",
                chat_id,
                session_id,
                current.id,
                current.status,
                step.id,
            )
            return current

        matching_step = next((candidate for candidate in current.steps if candidate.id == step.id), None)
        if matching_step is None or matching_step.status != "running":
            logger.info(
                "Skipping local hover completion because step is no longer running: chat_id=%s session_id=%s step_id=%s step_found=%s step_status=%s",
                chat_id,
                session_id,
                step.id,
                matching_step is not None,
                matching_step.status if matching_step is not None else None,
            )
            return current

        result = await self._complete_step(
            chat_id=chat_id,
            session_id=session_id,
            step_id=step.id,
            detail=(
                "CoPaw 本地悬停等待 "
                f"{self._format_hover_duration_seconds(duration_seconds)} 秒后自动完成；"
                "未向 VLA 下发指令。"
            ),
        )
        logger.info(
            "Requested local hover completion: chat_id=%s session_id=%s step_id=%s",
            chat_id,
            session_id,
            step.id,
        )
        if result is not None:
            return result

        current = await self.get_session(chat_id)
        if current is None:
            raise ValueError(f"No flight session found for chat {chat_id}")
        return current

    @staticmethod
    def _find_next_pending_step_index(session: FlightSession) -> int | None:
        for idx, step in enumerate(session.steps):
            if step.status == "pending":
                return idx
        return None

    @staticmethod
    def _build_flight_step_from_plan_step(step) -> FlightTaskStep:
        return FlightTaskStep(
            task_id=(
                getattr(step, "task_id", None)
                if getattr(step, "task_id", None) is not None
                else DEFAULT_FLIGHT_TASK_ID
            ),
            string=str(getattr(step, "string", "") or "").strip(),
            title=str(getattr(step, "title", "") or "").strip() or None,
            destination=str(getattr(step, "destination", "") or "").strip() or None,
            tool_name=str(getattr(step, "tool_name", "") or "").strip() or None,
            tool_input=dict(getattr(step, "tool_input", {}) or {}),
            replan_instruction=str(
                getattr(step, "replan_instruction", "") or ""
            ).strip()
            or None,
        )

    async def _complete_step(
        self,
        chat_id: str,
        session_id: str,
        step_id: str,
        *,
        detail: str | None,
        followup_steps: list[FlightTaskStep] | None = None,
        replace_remaining: bool = False,
        increment_auto_replan: bool = False,
    ) -> FlightSession | None:
        next_step: FlightTaskStep | None = None
        resolved_chat_id: str | None = None
        resolved_session_id: str | None = None
        notify_text: str | None = None
        completed_non_tool_step = False
        session_terminal = False

        async with self._lock:
            resolved = await self._resolve_step_identity_locked(
                chat_id=chat_id,
                session_id=session_id,
                step_id=step_id,
            )
            if resolved is None:
                logger.warning(
                    "Ignoring step completion because no active step matched: chat_id=%s session_id=%s step_id=%s",
                    chat_id,
                    session_id,
                    step_id,
                )
                return None

            resolved_chat_id, session, step_index = resolved
            resolved_session_id = session.id
            step = session.steps[step_index]
            now = utc_now_iso()

            session.current_step_index = step_index
            step.status = "done"
            step.finished_at = now
            step.detail = detail
            completed_non_tool_step = step.tool_name is None
            if replace_remaining:
                session.steps = (
                    session.steps[: step_index + 1]
                    + [candidate.model_copy(deep=True) for candidate in (followup_steps or [])]
                )
            elif followup_steps:
                session.steps[step_index + 1 : step_index + 1] = [
                    candidate.model_copy(deep=True) for candidate in followup_steps
                ]
            if increment_auto_replan:
                session.auto_replan_count += 1
            notify_text = f"Step done: {step.title}"
            if session.auto_advance:
                next_step = self._prepare_next_step(session)
            else:
                session.current_step_index = None
                session.status = (
                    "finished"
                    if all(s.status == "done" for s in session.steps)
                    else "draft"
                )
            if next_step is None and all(s.status == "done" for s in session.steps):
                session.status = "finished"
                session.current_step_index = None

            session.last_event = "running" if next_step is not None else "done"
            session.updated_at = now
            session_terminal = session.status in {"finished", "failed", "cancelled"}
            logger.info(
                "Completed flight step: chat_id=%s session_id=%s step_index=%s step_id=%s title=%s next_step_id=%s session_status=%s auto_advance=%s",
                resolved_chat_id,
                session.id,
                step_index,
                step.id,
                step.title or step.string,
                next_step.id if next_step is not None else None,
                session.status,
                session.auto_advance,
            )
            await self._store_session_locked(resolved_chat_id, session)

        if notify_text and resolved_chat_id:
            await self._push_chat_update(resolved_chat_id, notify_text)

        if resolved_session_id is not None and completed_non_tool_step:
            await self._vision_service.stop_jobs_for_session(
                resolved_session_id,
                monitor_until="next_non_tool_step_done",
                reason="next_non_tool_step_done",
            )
        if resolved_session_id is not None and session_terminal:
            await self._vision_service.stop_jobs_for_session(
                resolved_session_id,
                reason="session_end",
            )

        if resolved_chat_id is None or resolved_session_id is None:
            return None
        if next_step is not None:
            return await self._dispatch_prepared_step(
                resolved_chat_id,
                resolved_session_id,
                next_step,
            )
        return await self.get_session(resolved_chat_id)

    async def _replan_after_tool_step(
        self,
        *,
        chat_id: str,
        step: FlightTaskStep,
        tool_result: str,
    ) -> list[FlightTaskStep]:
        session = await self.get_session(chat_id)
        if session is None:
            raise ValueError(f"No flight session found for chat {chat_id}")
        if session.auto_replan_count >= _MAX_AUTO_REPLAN_PER_SESSION:
            raise RuntimeError(
                "自动续规划次数已达到上限，请根据当前结果手动重新规划。"
            )
        if self._chat_manager is None:
            raise RuntimeError("Flight service is not attached to a chat manager")

        chat = await self._chat_manager.get_chat(chat_id)
        if chat is None:
            raise ValueError(f"Chat not found: {chat_id}")

        running_cfg = getattr(getattr(load_config(), "agents", None), "running", None)
        configured_max_steps = int(getattr(running_cfg, "plan_max_steps", 5) or 5)
        configured_max_steps = max(configured_max_steps, 1)

        step_index = next(
            (idx for idx, candidate in enumerate(session.steps) if candidate.id == step.id),
            None,
        )
        completed_steps = (
            session.steps[: step_index + 1]
            if step_index is not None
            else [candidate for candidate in session.steps if candidate.status == "done"] + [step]
        )
        remaining_budget = max(1, configured_max_steps - len(completed_steps))
        replanning_query = (
            (step.replan_instruction or "").strip()
            or (session.original_user_query or "").strip()
            or session.goal
        )

        followup_plan = await generate_followup_execution_plan(
            original_user_query=(session.original_user_query or session.goal or "").strip(),
            replan_instruction=replanning_query,
            tool_result=self._normalize_tool_result_for_replan(
                step,
                tool_result,
            ),
            completed_steps=completed_steps,
            env_context=build_env_context(
                session_id=chat.session_id,
                user_id=chat.user_id,
                channel=chat.channel,
                working_dir=str(WORKING_DIR),
            ),
            max_steps=remaining_budget,
            language=session.language,
        )
        followup_steps = [
            self._build_flight_step_from_plan_step(candidate)
            for candidate in followup_plan.steps
        ]
        return followup_steps

    @staticmethod
    def _try_parse_navigation_result(payload: str) -> dict[str, Any] | list | None:
        """解析 amap_navigation 的 JSON 结果。"""
        try:
            parsed = json.loads(payload)
            if isinstance(parsed, (dict, list)):
                return parsed
            return None
        except Exception:  # pylint: disable=broad-except
            pass

        # 尝试截取首个 JSON 数组或对象
        array_start = payload.find("[")
        array_end = payload.rfind("]")
        if array_start != -1 and array_end != -1 and array_end > array_start:
            snippet = payload[array_start : array_end + 1]
            try:
                parsed = json.loads(snippet)
                if isinstance(parsed, list):
                    return parsed
            except Exception:  # pylint: disable=broad-except
                pass

        start = payload.find("{")
        end = payload.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None
        snippet = payload[start : end + 1]
        try:
            parsed = json.loads(snippet)
        except Exception:  # pylint: disable=broad-except
            return None
        return parsed if isinstance(parsed, dict) else None

    async def _start_background_vision_step(
        self,
        chat_id: str,
        session_id: str,
        step: FlightTaskStep,
    ) -> FlightSession:
        normalized_input = self._normalize_tool_input(
            step.tool_name or "vision_analyze",
            {
                key: value
                for key, value in dict(step.tool_input or {}).items()
                if key not in _RESERVED_TOOL_INPUT_KEYS
            },
        )
        job = await self._vision_service.start_background_job(
            chat_id=chat_id,
            flight_session_id=session_id,
            step=step,
            tool_input=normalized_input,
        )
        result = await self._complete_step(
            chat_id=chat_id,
            session_id=session_id,
            step_id=step.id,
            detail=(
                "后台视觉任务已启动，飞行步骤将继续并行执行。"
                f" job_id={job.id}，stop_policy={job.stop_policy}"
            ),
        )
        if result is not None:
            return result

        session = await self.get_session(chat_id)
        if session is None:
            raise ValueError(f"No flight session found for chat {chat_id}")
        return session

    @staticmethod
    def _is_observation_start_step(step: FlightTaskStep) -> bool:
        return (step.tool_name or "").strip().lower() == START_VIDEO_OBSERVATION_TOOL_NAME

    @staticmethod
    def _is_observation_finish_step(step: FlightTaskStep) -> bool:
        return (step.tool_name or "").strip().lower() == FINISH_VIDEO_OBSERVATION_TOOL_NAME

    @staticmethod
    def _resolve_default_vision_topic_config() -> tuple[str, str]:
        """Return the configured ROS vision topic and topic_type."""
        try:
            settings = load_vision_settings()
        except Exception:
            logger.debug(
                "Failed to load vision settings; falling back to legacy ROS video topic defaults",
                exc_info=True,
            )
            return "/camera/color/image_raw", "auto"

        topic = str(settings.ros.default_topic or "").strip() or "/camera/color/image_raw"
        topic_type = str(settings.ros.default_topic_type or "").strip() or "auto"
        return topic, topic_type

    @classmethod
    def _normalize_observation_start_input(
        cls,
        tool_input: dict[str, object] | None,
    ) -> dict[str, object]:
        payload = dict(tool_input or {})
        default_topic, default_topic_type = cls._resolve_default_vision_topic_config()
        payload.setdefault("source", "ros_mission")
        payload.setdefault("topic", default_topic)
        payload.setdefault("topic_type", default_topic_type)
        payload["run_mode"] = "background"
        payload["monitor_until"] = "manual_stop"
        payload["background"] = True
        payload["parallel"] = True
        payload.setdefault("duration_sec", 0.0)
        return payload

    @staticmethod
    def _resolve_observation_key(
        tool_input: dict[str, object] | None,
    ) -> str:
        return str((tool_input or {}).get("observation_key") or "").strip()

    async def _execute_observation_start_step(
        self,
        chat_id: str,
        session_id: str,
        step: FlightTaskStep,
    ) -> FlightSession:
        normalized_input = self._normalize_observation_start_input(step.tool_input)
        if not str(normalized_input.get("summary_instruction") or "").strip():
            raise RuntimeError(
                "start_video_observation requires summary_instruction."
            )

        job = await self._vision_service.start_background_job(
            chat_id=chat_id,
            flight_session_id=session_id,
            step=step,
            tool_input=normalized_input,
        )
        observation_key = self._resolve_observation_key(normalized_input)
        detail = (
            "视频观察会话已启动，后续飞行动作将继续执行；"
            f"job_id={job.id}"
        )
        if observation_key:
            detail += f"，observation_key={observation_key}"
        result = await self._complete_step(
            chat_id=chat_id,
            session_id=session_id,
            step_id=step.id,
            detail=detail,
        )
        if result is not None:
            return result

        session = await self.get_session(chat_id)
        if session is None:
            raise ValueError(f"No flight session found for chat {chat_id}")
        return session

    async def _execute_observation_finish_step(
        self,
        chat_id: str,
        session_id: str,
        step: FlightTaskStep,
    ) -> FlightSession:
        observation_key = self._resolve_observation_key(step.tool_input)
        job, tool_response_text = await self._vision_service.finish_observation(
            flight_session_id=session_id,
            observation_key=observation_key or None,
            reason="finish_video_observation",
        )

        effective_step = step.model_copy(deep=True)
        effective_step.tool_input = dict(effective_step.tool_input or {})
        start_tool_input = dict(job.tool_input or {})
        for key in (
            "summary_instruction",
            "source",
            "video_filename",
            "observation_key",
        ):
            if key in start_tool_input and not effective_step.tool_input.get(key):
                effective_step.tool_input[key] = start_tool_input[key]

        assistant_result_text = self._build_user_visible_tool_result(
            effective_step,
            tool_response_text,
        )
        if assistant_result_text:
            await self._append_assistant_chat_message(
                chat_id,
                assistant_result_text,
                message_id=f"tool_result_{step.id}",
            )

        followup_steps: list[FlightTaskStep] | None = None
        replace_remaining = False
        increment_auto_replan = False
        if (step.replan_instruction or "").strip():
            followup_steps = await self._replan_after_tool_step(
                chat_id=chat_id,
                step=effective_step,
                tool_result=tool_response_text,
            )
            replace_remaining = True
            increment_auto_replan = True
            await self._push_chat_update(
                chat_id,
                "Observation session finished. Remaining steps have been auto-replanned.",
            )

        result = await self._complete_step(
            chat_id=chat_id,
            session_id=session_id,
            step_id=step.id,
            detail=tool_response_text,
            followup_steps=followup_steps,
            replace_remaining=replace_remaining,
            increment_auto_replan=increment_auto_replan,
        )
        if result is not None:
            return result

        session = await self.get_session(chat_id)
        if session is None:
            raise ValueError(f"No flight session found for chat {chat_id}")
        return session

    async def _dispatch_prepared_step(
        self,
        chat_id: str,
        session_id: str,
        step: FlightTaskStep,
    ) -> FlightSession:
        logger.info(
            "Dispatching prepared flight step: chat_id=%s session_id=%s step_id=%s title=%s task_id=%s tool_name=%s is_local_hover=%s",
            chat_id,
            session_id,
            step.id,
            step.title or step.string,
            step.task_id,
            step.tool_name,
            self._is_local_hover_step(step),
        )
        if self._is_observation_start_step(step):
            await self._push_chat_update(
                chat_id,
                f"Starting observation session: {step.title}",
            )
            return await self._execute_observation_start_step(chat_id, session_id, step)
        if self._is_observation_finish_step(step):
            await self._push_chat_update(
                chat_id,
                f"Finishing observation session: {step.title}",
            )
            return await self._execute_observation_finish_step(chat_id, session_id, step)
        if step.tool_name and is_background_vision_step(step.tool_name, step.tool_input):
            await self._push_chat_update(
                chat_id,
                f"Starting background vision step: {step.title}",
            )
            return await self._start_background_vision_step(chat_id, session_id, step)
        if step.tool_name and step.tool_name.strip() == EXEC_ANSWER_TOOL_NAME:
            answer_text = str((step.tool_input or {}).get("text") or step.string or "").strip()
            await self._push_chat_update(chat_id, answer_text or step.title)
            result = await self._complete_step(
                chat_id=chat_id,
                session_id=session_id,
                step_id=step.id,
                detail=answer_text or "Completed respond.answer step.",
            )
            if result is not None:
                return result
            session = await self.get_session(chat_id)
            if session is None:
                raise ValueError(f"No flight session found for chat {chat_id}")
            return session
        if step.tool_name and not is_exec_dispatchable_tool(step.tool_name):
            await self._push_chat_update(chat_id, f"Executing tool step: {step.title}")
            return await self._execute_tool_step(chat_id, session_id, step)
        if self._is_local_hover_step(step):
            await self._push_chat_update(chat_id, f"Executing local hover step: {step.title}")
            return await self._execute_local_hover_step(chat_id, session_id, step)
        if self._is_non_executable_condition_step(step):
            await self._push_chat_update(
                chat_id,
                f"Skipping non-executable condition step: {step.title or step.string}",
            )
            result = await self._complete_step(
                chat_id=chat_id,
                session_id=session_id,
                step_id=step.id,
                detail="Skipped non-executable condition placeholder.",
            )
            if result is not None:
                return result
            session = await self.get_session(chat_id)
            if session is None:
                raise ValueError(f"No flight session found for chat {chat_id}")
            return session

        # Map previews may contain GPS waypoint arrays. They are not v1 actions.
        envelope = self._build_envelope(session_id, chat_id, step)
        error = self._publish_exec_request(envelope)
        if error:
            logger.warning(
                "Flight dispatch failed for session=%s step=%s: %s",
                session_id,
                step.id,
                error,
            )
            await self.ingest_status_event(
                FlightStatusEvent(
                    flight_session_id=session_id,
                    chat_id=chat_id,
                    step_id=step.id,
                    task_id=step.task_id,
                    status="fail",
                    detail=error,
                ),
            )
            session = await self.get_session(chat_id)
            if session is None:
                raise ValueError(f"No flight session found for chat {chat_id}")
            return session
        self._advance_pre_navigation_route_after_publish(
            chat_id=chat_id,
            session_id=session_id,
            step=step,
        )
        await self._push_chat_update(chat_id, f"Executing step: {envelope.title}")
        session = await self.get_session(chat_id)
        if session is None:
            raise ValueError(f"No flight session found for chat {chat_id}")
        return session

    async def _execute_tool_step(
        self,
        chat_id: str,
        session_id: str,
        step: FlightTaskStep,
    ) -> FlightSession:
        try:
            skipped_demo_mode_vqa_failure = False
            tool_input_preview = ""
            try:
                tool_input_preview = json.dumps(
                    step.tool_input or {}, ensure_ascii=False
                )
            except Exception:
                tool_input_preview = str(step.tool_input or "")
            if tool_input_preview:
                max_len = 600
                if len(tool_input_preview) > max_len:
                    tool_input_preview = (
                        f"{tool_input_preview[:400]}...{tool_input_preview[-150:]}"
                    )
                await self._push_chat_update(
                    chat_id,
                    f"Tool input ({step.tool_name}): {tool_input_preview}",
                )
                logger.info(
                    "Tool input (%s): %s",
                    step.tool_name,
                    tool_input_preview,
                )
            tool_response_text = await self._run_tool_step(step)
            vision_failure_message = extract_vision_failure_message(tool_response_text)
            if vision_failure_message:
                if self._should_skip_demo_mode_vqa_failure(step, vision_failure_message):
                    skipped_demo_mode_vqa_failure = True
                    logger.info(
                        "Skipping VQA vision failure in demo mode: chat_id=%s step_id=%s tool=%s failure=%s",
                        chat_id,
                        step.id,
                        step.tool_name,
                        vision_failure_message,
                    )
                    tool_response_text = self._build_demo_mode_vqa_placeholder(step)
                else:
                    raise RuntimeError(vision_failure_message)
            assistant_result_text = (
                None
                if skipped_demo_mode_vqa_failure
                else self._build_user_visible_tool_result(
                    step,
                    tool_response_text,
                )
            )
            if assistant_result_text:
                await self._append_assistant_chat_message(
                    chat_id,
                    assistant_result_text,
                    message_id=f"tool_result_{step.id}",
                )
            followup_steps: list[FlightTaskStep] | None = None
            replace_remaining = False
            increment_auto_replan = False
            if (
                (step.replan_instruction or "").strip()
                and not skipped_demo_mode_vqa_failure
            ):
                followup_steps = await self._replan_after_tool_step(
                    chat_id=chat_id,
                    step=step,
                    tool_result=tool_response_text,
                )
                replace_remaining = True
                increment_auto_replan = True
                await self._push_chat_update(
                    chat_id,
                    "Tool result received. Remaining steps have been auto-replanned.",
                )
            result = await self._complete_step(
                chat_id=chat_id,
                session_id=session_id,
                step_id=step.id,
                detail=tool_response_text,
                followup_steps=followup_steps,
                replace_remaining=replace_remaining,
                increment_auto_replan=increment_auto_replan,
            )
            if result is not None:
                return result
        except Exception as exc:
            logger.exception("Tool step execution failed: chat=%s step=%s", chat_id, step.id)
            await self._push_chat_update(
                chat_id,
                f"Tool error ({step.tool_name}): {exc}",
            )
            result = await self.ingest_status_event(
                FlightStatusEvent(
                    flight_session_id=session_id,
                    chat_id=chat_id,
                    step_id=step.id,
                    task_id=step.task_id,
                    status="fail",
                    detail=str(exc),
                ),
            )
            if result is not None:
                return result

        session = await self.get_session(chat_id)
        if session is None:
            raise ValueError(f"No flight session found for chat {chat_id}")
        return session

    @staticmethod
    def _normalize_tool_input(
        tool_name: str,
        tool_input: dict[str, object] | None,
    ) -> dict[str, object]:
        """Normalize legacy/current parameter aliases before tool dispatch."""
        normalized = dict(tool_input or {})

        if tool_name == "summary_video":
            # Keep legacy `TOOL[summary_video] {"summary_instruction": ...}`
            # compatible with the wrapper's historical `instruction` arg.
            summary_instruction = normalized.pop("summary_instruction", None)
            instruction = normalized.get("instruction")
            if summary_instruction and not instruction:
                normalized["instruction"] = summary_instruction
            return normalized

        if tool_name in {
            "vision_analyze",
            "analyze_current_camera",
            "capture_ros_mission",
        }:
            # Also accept the older `instruction` alias if it appears in a
            # legacy tool call or hand-written plan step.
            instruction = normalized.pop("instruction", None)
            summary_instruction = normalized.get("summary_instruction")
            if instruction and not summary_instruction:
                normalized["summary_instruction"] = instruction

        return normalized

    @staticmethod
    async def _iterate_tool_responses(tool_execution):
        """Yield tool responses from async-generators, coroutines or values."""
        current = tool_execution
        if inspect.isawaitable(current):
            current = await current

        if hasattr(current, "__aiter__"):
            async for item in current:
                yield item
            return

        if current is None:
            return

        yield current

    async def _run_tool_step(self, step: FlightTaskStep) -> str:
        if not step.tool_name:
            raise RuntimeError("tool_name is required for tool steps")

        normalized_input = self._normalize_tool_input(
            step.tool_name,
            {
                key: value
                for key, value in dict(step.tool_input or {}).items()
                if key not in _RESERVED_TOOL_INPUT_KEYS
            },
        )

        tool_call: ToolUseBlock = {
            "type": "tool_use",
            "id": step.id,
            "name": step.tool_name,
            "input": normalized_input,
            "raw_input": "",
        }

        parts: list[str] = []
        async for resp in self._iterate_tool_responses(
            self._toolkit.call_tool_function(tool_call)
        ):
            for block in getattr(resp, "content", []) or []:
                if isinstance(block, dict):
                    if block.get("type") == "text" and block.get("text"):
                        parts.append(str(block["text"]))
                    continue
                if getattr(block, "type", None) == "text":
                    text = getattr(block, "text", "")
                    if text:
                        parts.append(str(text))

        return "\n".join(parts).strip() or "Tool step completed"

    async def _push_chat_update(self, chat_id: str, text: str) -> None:
        if self._chat_manager is None:
            return
        chat = await self._chat_manager.get_chat(chat_id)
        if chat is None:
            return
        session_id = getattr(chat, "session_id", None)
        if session_id:
            await push_console_message(session_id, text)
