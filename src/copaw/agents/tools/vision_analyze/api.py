
# -*- coding: utf-8 -*-
"""Public API for the refactored vision subsystem."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
from typing import AsyncGenerator

from agentscope.message import TextBlock
from agentscope.tool import ToolResponse

from .input import (
    build_observation_request,
    build_photo_request,
    build_video_request,
)
from .models import VisionRequest, VisionResult
from .pipeline import VisionPipeline
from .service import VisionService

logger = logging.getLogger(__name__)

_DEFAULT_VISION_SERVICE: VisionService | None = None
_PLAN_APPROVAL_DEMO_MODE_ENV = "COPAW_PLAN_APPROVAL_DEMO_MODE"


def _extract_language_from_env_context() -> str | None:
    """Extract language setting from environment context if available."""
    # Check if there's a thread-local language setting
    if hasattr(threading.current_thread(), 'copaw_language'):
        return getattr(threading.current_thread(), 'copaw_language')

    # Check environment variable as fallback
    return os.environ.get('COPAW_RUNTIME_LANGUAGE')


def _translate_vision_result_if_needed(text: str) -> str:
    """Translate vision result from Chinese to English if language is 'en'."""
    language = _extract_language_from_env_context()

    if not language or not language.startswith('en'):
        return text

    # Language is English, need to translate
    normalized_text = (text or "").strip()
    if not normalized_text:
        return text

    try:
        from ....translator import translate_texts
        translated = translate_texts(
            [normalized_text],
            from_lang="zh-CHS",
            to_lang="en",
        )
        result = (translated[0] if translated else "") or ""
        logger.info(f"Vision result translated from zh to en: {len(normalized_text)} -> {len(result)} chars")
        return result.strip() or text
    except Exception as e:
        logger.warning(f"Failed to translate vision result: {e}")
        return text


def text_response(text: str) -> ToolResponse:
    return ToolResponse(content=[TextBlock(type="text", text=text)])


def result_to_tool_response(result: VisionResult) -> ToolResponse:
    original_text = result.to_text()
    translated_text = _translate_vision_result_if_needed(original_text)
    return text_response(translated_text)


async def execute_request(request: VisionRequest) -> VisionResult:
    pipeline = VisionPipeline()
    return await pipeline.run(request)


def _is_truthy_env(name: str, default: str = "false") -> bool:
    raw = os.environ.get(name, default)
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def _is_missing_ros_publisher_error(message: str) -> bool:
    normalized = (message or "").strip()
    return (
        "没有从 topic " in normalized
        and "连接到任何发布者" in normalized
    )


def build_demo_mode_missing_publisher_response(
    request: VisionRequest,
    exc: Exception,
) -> ToolResponse | None:
    if not _is_truthy_env(_PLAN_APPROVAL_DEMO_MODE_ENV):
        return None
    if request.source.kind != "ros_topic":
        return None
    if not _is_missing_ros_publisher_error(str(exc)):
        return None

    topic = (request.source.topic or "").strip() or "/camera/color/image_raw"
    if request.source.media_kind == "video":
        return text_response(
            "演示模式："
            f"未连接到视觉 topic {topic}，已跳过视频采集。"
            "当前无法生成真实视觉分析结果。"
        )

    return text_response(
        "演示模式："
        f"未连接到视觉 topic {topic}，已跳过实时相机采集。"
        "当前无法根据实时画面确认结果。"
    )


async def execute_request_as_tool_response(
    request: VisionRequest,
    *,
    failure_prefix: str = "视觉分析失败",
) -> ToolResponse:
    try:
        result = await execute_request(request)
    except Exception as exc:  # pylint: disable=broad-except
        demo_response = build_demo_mode_missing_publisher_response(request, exc)
        if demo_response is not None:
            logger.info(
                "Using demo-mode vision fallback for request=%s topic=%s error=%s",
                request.request_id,
                request.source.topic,
                exc,
            )
            return demo_response
        logger.warning("Vision request failed: %s", exc, exc_info=True)
        return text_response(f"{failure_prefix}：{exc}")
    return result_to_tool_response(result)


async def get_default_vision_service() -> VisionService:
    global _DEFAULT_VISION_SERVICE
    if _DEFAULT_VISION_SERVICE is None:
        _DEFAULT_VISION_SERVICE = VisionService()
    await _DEFAULT_VISION_SERVICE.start()
    return _DEFAULT_VISION_SERVICE


async def take_photo(
    summary_instruction: str = "",
    topic: str | None = None,
    topic_type: str | None = None,
    save_dir: str | None = None,
    wait_timeout_sec: float | None = None,
    image_filename: str | None = None,
) -> ToolResponse:
    """Capture one image and immediately analyze it."""
    request = build_photo_request(
        summary_instruction=summary_instruction,
        topic=topic,
        topic_type=topic_type,  # type: ignore[arg-type]
        save_dir=save_dir,
        wait_timeout_sec=wait_timeout_sec,
        image_filename=image_filename,
    )
    return await execute_request_as_tool_response(request)


async def take_photo_stream(
    summary_instruction: str = "",
    topic: str | None = None,
    topic_type: str | None = None,
    save_dir: str | None = None,
    wait_timeout_sec: float | None = None,
    image_filename: str | None = None,
) -> AsyncGenerator[ToolResponse, None]:
    yield await take_photo(
        summary_instruction=summary_instruction,
        topic=topic,
        topic_type=topic_type,
        save_dir=save_dir,
        wait_timeout_sec=wait_timeout_sec,
        image_filename=image_filename,
    )


async def record_video(
    summary_instruction: str = "",
    topic: str | None = None,
    topic_type: str | None = None,
    save_dir: str | None = None,
    duration_sec: float | None = None,
    fps: float | None = None,
    video_filename: str | None = None,
) -> ToolResponse:
    """Capture a bounded video clip and analyze it."""
    request = build_video_request(
        summary_instruction=summary_instruction,
        topic=topic,
        topic_type=topic_type,  # type: ignore[arg-type]
        save_dir=save_dir,
        duration_sec=duration_sec,
        fps=fps,
        video_filename=video_filename,
    )
    return await execute_request_as_tool_response(request)


async def record_video_stream(
    summary_instruction: str = "",
    topic: str | None = None,
    topic_type: str | None = None,
    save_dir: str | None = None,
    duration_sec: float | None = None,
    fps: float | None = None,
    video_filename: str | None = None,
) -> AsyncGenerator[ToolResponse, None]:
    yield await record_video(
        summary_instruction=summary_instruction,
        topic=topic,
        topic_type=topic_type,
        save_dir=save_dir,
        duration_sec=duration_sec,
        fps=fps,
        video_filename=video_filename,
    )


async def observe_video_async(
    summary_instruction: str = "",
    topic: str | None = None,
    topic_type: str | None = None,
    save_dir: str | None = None,
    fps: float | None = None,
    video_filename: str | None = None,
    monitor_until: str | None = None,
    max_duration_sec: float | None = None,
    observation_key: str = "",
    event_name: str = "",
) -> ToolResponse:
    """Start a background observation job and return immediately."""
    request = build_observation_request(
        summary_instruction=summary_instruction,
        topic=topic,
        topic_type=topic_type,  # type: ignore[arg-type]
        save_dir=save_dir,
        fps=fps,
        video_filename=video_filename,
        stop_policy=monitor_until,
        max_duration_sec=max_duration_sec,
        observation_key=observation_key,
        event_name=event_name,
    )
    service = await get_default_vision_service()
    job = await service.start_background_request(
        request,
        title=event_name or "后台视觉观察",
    )
    return text_response(
        "后台视觉观察已启动。"
        f" job_id={job.id} stop_policy={job.request.runtime.stop_policy}"
    )


async def observe_video_async_stream(
    summary_instruction: str = "",
    topic: str | None = None,
    topic_type: str | None = None,
    save_dir: str | None = None,
    fps: float | None = None,
    video_filename: str | None = None,
    monitor_until: str | None = None,
    max_duration_sec: float | None = None,
    observation_key: str = "",
    event_name: str = "",
) -> AsyncGenerator[ToolResponse, None]:
    yield await observe_video_async(
        summary_instruction=summary_instruction,
        topic=topic,
        topic_type=topic_type,
        save_dir=save_dir,
        fps=fps,
        video_filename=video_filename,
        monitor_until=monitor_until,
        max_duration_sec=max_duration_sec,
        observation_key=observation_key,
        event_name=event_name,
    )
