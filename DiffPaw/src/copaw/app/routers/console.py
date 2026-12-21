# -*- coding: utf-8 -*-
"""Console API: push messages and runtime metadata for the frontend."""

from __future__ import annotations

import logging
import math
import os
import socket
import asyncio
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from ...constant import WORKING_DIR
from ...config import load_config
from ...config.config import get_local_env
from ...agents.tools.vision_analyze.capture import capture_photo_blocking
from ...agents.tools.vision_analyze.input import build_photo_request
from ...agents.tools.vision_analyze.settings import load_vision_settings

router = APIRouter(prefix="/console", tags=["console"])
RUNTIME_CTX_TAG = "[RUNTIME_CTX]" 
_DEFAULT_BATTERY_TOPIC = "/mavros/battery"
_DEFAULT_BATTERY_TOPIC_TYPE = "sensor_msgs/BatteryState"
_DEFAULT_BATTERY_TIMEOUT_SEC = 5
_DEFAULT_BATTERY_ENV_VAR = "DRONE_BATTERY_VOLTAGE"
_BATTERY_UNIT = "V"

logger = logging.getLogger(__name__)
_CURRENT_CAMERA_PREVIEW_DIR = (
    WORKING_DIR / "data" / "vision_preview" / "current_camera"
)
_CURRENT_CAMERA_PREVIEW_FILENAME = "latest_preview.jpg"
_CURRENT_CAMERA_PREVIEW_WAIT_TIMEOUT_SEC = 0.4


def _is_truthy_env(name: str, default: str = "false") -> bool:
    raw = os.environ.get(name, default)
    return raw.strip().lower() in {"true", "1", "yes"}


# ##MODIFTY: 新增本地IP探测函数，用于动态生成运行时上下文中的 ip 字段
def _resolve_local_ip() -> str:
    """Best-effort local IP detection without external dependency."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            out = sock.getsockname()[0]
        finally:
            sock.close()
        return out
    except OSError:
        return "127.0.0.1"


# ##MODIFTY: 从环境变量解析电压，仅作为 ROS 不可用时的兼容回退
def _normalize_battery_voltage(value: object) -> float | None:
    """Normalize battery voltage values into a finite positive float."""
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric) or numeric <= 0.0:
        return None
    return round(numeric, 2)


def _read_battery_voltage_from_env() -> float | None:
    """Return battery voltage from env when configured."""
    battery_raw = os.environ.get(_DEFAULT_BATTERY_ENV_VAR, "").strip()
    try:
        battery = float(battery_raw)
    except ValueError:
        return None
    return _normalize_battery_voltage(battery)


def _read_battery_voltage_from_config() -> float | None:
    """Return fallback battery voltage from config.json when configured."""
    try:
        config = load_config()
    except Exception:
        logger.debug(
            "Failed to load config battery fallback for runtime context",
            exc_info=True,
        )
        return None

    runtime_context = getattr(config, "runtime_context", None)
    if runtime_context is None:
        return None
    return _normalize_battery_voltage(
        getattr(runtime_context, "battery_voltage", None),
    )


def _resolve_battery_topic() -> str:
    """Return the ROS battery topic used by runtime context."""
    return os.environ.get(
        "COPAW_RUNTIME_CONTEXT_BATTERY_TOPIC",
        _DEFAULT_BATTERY_TOPIC,
    ).strip() or _DEFAULT_BATTERY_TOPIC


def _resolve_battery_timeout_sec() -> float:
    """Return a small wait timeout for fetching one ROS battery sample."""
    raw = os.environ.get("COPAW_RUNTIME_CONTEXT_BATTERY_TIMEOUT_SEC", "").strip()
    try:
        timeout_sec = float(raw)
    except ValueError:
        timeout_sec = _DEFAULT_BATTERY_TIMEOUT_SEC
    return timeout_sec


def _format_battery_voltage(value: float) -> str:
    """Format battery voltage for human-readable runtime context."""
    return f"{value:.2f}".rstrip("0").rstrip(".") + _BATTERY_UNIT


def _voltage_to_percentage(voltage: float) -> int:
    """Convert battery voltage to percentage using the same formula as frontend.

    Frontend formula (Header.tsx):
    - BATTERY_VOLTAGE_MAX = 25.2V
    - BATTERY_VOLTAGE_MIN = 17.3V
    - BATTERY_PERCENTAGE_EXPONENT = 0.9
    """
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


def _extract_battery_voltage_from_msg(msg: object) -> float | None:
    """Extract battery voltage from a ROS ``BatteryState``-like object."""
    return _normalize_battery_voltage(getattr(msg, "voltage", None))


def _ensure_runtime_context_ros_node(rospy_module: object) -> None:
    """Initialize a lightweight ROS node only when the process has none yet."""
    core = getattr(rospy_module, "core", None)
    is_initialized = getattr(core, "is_initialized", None)
    if callable(is_initialized) and is_initialized():
        return

    node_name = os.environ.get(
        "COPAW_RUNTIME_CONTEXT_ROS_NODE_NAME",
        "copaw_runtime_context",
    ).strip() or "copaw_runtime_context"

    try:
        rospy_module.init_node(  # type: ignore[attr-defined]
            node_name,
            anonymous=True,
            disable_signals=True,
        )
    except Exception:
        if callable(is_initialized) and is_initialized():
            return
        raise


def _read_battery_voltage_from_ros(topic: str) -> float | None:
    """Read the latest battery voltage from ROS ``sensor_msgs/BatteryState``."""
    try:
        import rospy  # type: ignore
        from sensor_msgs.msg import BatteryState  # type: ignore
    except ModuleNotFoundError:
        return None
    except Exception:
        logger.debug(
            "Failed to import ROS battery dependencies for runtime context",
            exc_info=True,
        )
        return None

    try:
        _ensure_runtime_context_ros_node(rospy)
        msg = rospy.wait_for_message(
            topic,
            BatteryState,
            timeout=_resolve_battery_timeout_sec(),
        )
    except Exception:
        logger.debug(
            "Failed to read runtime-context battery from ROS topic %s",
            topic,
            exc_info=True,
        )
        return None
    return _extract_battery_voltage_from_msg(msg)


# ##MODIFTY: 新增运行时上下文头生成函数，动态拼接 ROS 真值电量和IP，供前端发送前注入
def build_runtime_context_header(language: str = "zh") -> dict[str, object]:
    """Build one-line runtime context injected to the current user turn only."""
    battery_topic = _resolve_battery_topic()
    battery = _read_battery_voltage_from_ros(battery_topic)
    battery_source = "ros"
    if battery is None:
        battery = _read_battery_voltage_from_env()
        battery_source = "env" if battery is not None else "unknown"
    if battery is None:
        battery = _read_battery_voltage_from_config()
        battery_source = "config" if battery is not None else "unknown"

    ip = _resolve_local_ip()
    battery_text = _format_battery_voltage(battery) if battery is not None else ("未知" if language == "zh" else "unknown")

    # Add percentage display
    if battery is not None:
        battery_percentage = _voltage_to_percentage(battery)
        battery_text = f"{battery_text}({battery_percentage}%)"

    if language == "zh":
        header = f"{RUNTIME_CTX_TAG} 当前无人机电量：{battery_text}, ip: {ip}"
    else:
        header = f"{RUNTIME_CTX_TAG} Current drone battery level: {battery_text}, ip: {ip}"

    # 读取MediaPanel显示配置
    enable_media_panel = _is_truthy_env("ENABLE_MEDIA_PANEL", "true")
    plan_approval_demo_mode = _is_truthy_env(
        "COPAW_PLAN_APPROVAL_DEMO_MODE",
        "false",
    )

    return {
        "tag": RUNTIME_CTX_TAG,
        "battery": battery,
        "battery_voltage": battery,
        "battery_unit": _BATTERY_UNIT,
        "battery_source": battery_source,
        "battery_topic": battery_topic,
        "battery_topic_type": _DEFAULT_BATTERY_TOPIC_TYPE,
        "ip": ip,
        "header": header,
        "enable_media_panel": enable_media_panel,
        "plan_approval_demo_mode": plan_approval_demo_mode,
    }


def _build_manual_recording_runtime_hint(snapshot: dict[str, object] | None) -> str:
    if not isinstance(snapshot, dict):
        return ""
    video_path = str(snapshot.get("video_path") or "").strip()
    if not video_path:
        return ""
    status = str(snapshot.get("status") or "").strip().lower()
    if status == "recording":
        return (
            f" 当前会话正在手动录制第一视角视频，固定路径：{video_path}；"
            "如果用户提到“这个视频/刚录的视频/录制的视频”，优先将其理解为该路径视频。"
        )
    if snapshot.get("file_exists") is True:
        return (
            f" 当前会话最近手动录制视频路径：{video_path}；"
            "如果用户提到“这个视频/刚录的视频/录制的视频”，优先将其理解为该路径视频。"
        )
    return ""


async def _capture_current_camera_preview_path() -> Path:
    settings = load_vision_settings()
    _CURRENT_CAMERA_PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    request = build_photo_request(
        save_dir=str(_CURRENT_CAMERA_PREVIEW_DIR),
        image_filename=_CURRENT_CAMERA_PREVIEW_FILENAME,
        wait_timeout_sec=_CURRENT_CAMERA_PREVIEW_WAIT_TIMEOUT_SEC,
        settings=settings,
    )
    bundle = await asyncio.to_thread(
        capture_photo_blocking,
        request,
        _CURRENT_CAMERA_PREVIEW_DIR,
        settings,
    )
    output_uri = str(bundle.output_uri or "").strip()
    if not output_uri:
        raise RuntimeError("Current camera preview capture returned an empty output path.")
    return Path(output_uri)


@router.get("/push-messages")
async def get_push_messages(
    session_id: str | None = Query(None, description="Optional session id"),
):
    """
    Return pending push messages. Without session_id: recent messages
    (all sessions, last 60s), not consumed so every tab sees them.
    """
    from ..console_push_store import get_recent, take

    if session_id:
        messages = await take(session_id)
    else:
        messages = await get_recent()
    return {"messages": messages}


@router.get("/current-camera-frame")
async def get_current_camera_frame():
    """Capture and return one current-camera preview frame for WebUI polling."""
    try:
        output_path = await _capture_current_camera_preview_path()
    except Exception as exc:
        logger.debug("Failed to capture current camera preview frame", exc_info=True)
        raise HTTPException(
            status_code=503,
            detail=f"Current camera preview unavailable: {exc}",
        ) from exc
    return FileResponse(output_path, media_type="image/jpeg")


# ##MODIFTY: 新增 runtime-context 接口，给前端提供每次发送前的临时上下文头
@router.get("/runtime-context")
async def get_runtime_context(
    request: Request,
    chat_id: str | None = Query(None, description="Optional chat id"),
    language: str = Query("zh", description="Language for runtime context"),
):
    """Return dynamic runtime context used for per-turn prompt prefix."""
    payload = build_runtime_context_header(language=language)
    if chat_id:
        flight_service = getattr(request.app.state, "flight_service", None)
        if flight_service is not None:
            try:
                snapshot = await flight_service.get_manual_recording_snapshot(chat_id)
            except Exception:
                logger.debug(
                    "Failed to load manual recording snapshot for runtime context: chat_id=%s",
                    chat_id,
                    exc_info=True,
                )
            else:
                payload["manual_recording"] = snapshot
                payload["header"] = str(payload.get("header") or "") + _build_manual_recording_runtime_hint(snapshot)
    return payload  # modify: 返回动态生成的无人机电量/IP header 给前端发送前使用


@router.get("/github-latest-commit")
async def get_github_latest_commit():
    """
    Check the latest commit on the demo_review_0328 branch.
    Requires GITHUB_TOKEN environment variable for private repo access.
    """
    import httpx

    github_token = get_local_env("GITHUB_TOKEN", "")
    repo = "Beatlesso/CoPaw"
    branch = "demo_review_0328"
    url = f"https://api.github.com/repos/{repo}/commits/{branch}"

    headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github.v3+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    # try:
    #     async with httpx.AsyncClient(timeout=10.0) as client:
    #         response = await client.get(url, headers=headers)

    #         if response.status_code == 404:
    #             raise HTTPException(
    #                 status_code=404,
    #                 detail=f"Repository {repo} or branch {branch} not found",
    #             )
    #         elif response.status_code == 401:
    #             raise HTTPException(
    #                 status_code=401,
    #                 detail="GitHub authentication failed. Check your GITHUB_TOKEN.",
    #             )
    #         elif response.status_code != 200:
    #             raise HTTPException(
    #                 status_code=response.status_code,
    #                 detail=f"GitHub API error: {response.text}",
    #             )

    #         data = response.json()
    #         return {
    #             "sha": data["sha"][:7],
    #             "full_sha": data["sha"],
    #             "message": data["commit"]["message"],
    #             "author": data["commit"]["author"]["name"],
    #             "date": data["commit"]["author"]["date"],
    #             "url": data["html_url"],
    #         }
    # except httpx.TimeoutException as exc:
    #     raise HTTPException(
    #         status_code=504,
    #         detail="GitHub API request timeout",
    #     ) from exc


@router.get("/transcription-config")
async def get_transcription_config():
    """Get transcription configuration from config.json."""
    try:
        config = load_config()
        asr_config = getattr(config.tools, "asr", None)
        if asr_config is None:
            return {
                "enabled": False,
                "provider": "dashscope",
                "model": "qwen3-asr-flash-realtime",
                "language": "zh",
            }

        return {
            "enabled": getattr(asr_config, "enabled", False),
            "provider": "dashscope",
            "dashscope_api_key": getattr(asr_config, "dashscope_api_key", ""),
            "model": getattr(asr_config, "model", "qwen3-asr-flash-realtime"),
            "language": getattr(asr_config, "language", "zh"),
            "enable_wake_word": getattr(asr_config, "enable_wake_word", False),
        }
    except Exception as exc:
        logger.error("Failed to load transcription config", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to load transcription config: {exc}",
        ) from exc


@router.post("/transcription-config")
async def update_transcription_config(request: Request):
    """Update transcription configuration in config.json."""
    try:
        body = await request.json()
        config = load_config()

        # Update asr config
        if not hasattr(config.tools, "asr"):
            from ...config.config import AsrConfig
            config.tools.asr = AsrConfig()

        config.tools.asr.enabled = body.get("enabled", True)
        config.tools.asr.dashscope_api_key = body.get("dashscope_api_key", "")
        config.tools.asr.model = body.get("model", "qwen3-asr-flash-realtime")
        config.tools.asr.language = body.get("language", "zh")
        config.tools.asr.enable_wake_word = body.get("enable_wake_word", False)

        # Save config
        from ...config import save_config
        save_config(config)

        return {"success": True}
    except Exception as exc:
        logger.error("Failed to save transcription config", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to save transcription config: {exc}",
        ) from exc
    # except httpx.RequestError as exc:
    #     raise HTTPException(
    #         status_code=503,
    #         detail=f"Failed to connect to GitHub API: {str(exc)}",
    #     ) from exc
