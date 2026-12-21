
# -*- coding: utf-8 -*-
"""Backward-compatible wrappers on top of the refactored vision subsystem."""
import asyncio
import logging
import threading
from typing import Any, AsyncGenerator

from agentscope.tool import ToolResponse

from .api import (
    build_demo_mode_missing_publisher_response,
    execute_request_as_tool_response,
    get_default_vision_service,
    text_response,
)
from .input import request_from_legacy_args
from .pipeline import VisionPipeline

logger = logging.getLogger(__name__)


def extract_vision_failure_message(text: str) -> str | None:
    """Return the tool failure text when the response is an error payload."""
    normalized = (text or "").strip()
    if not normalized:
        return None

    for prefix in (
        "视觉分析失败：",
        "图片分析失败：",
        "视频总结失败：",
    ):
        if normalized.startswith(prefix):
            return normalized
    return None


async def vision_analyze(
    source: str = "current_camera",
    summary_instruction: str = "",
    image_path_or_url: str = "",
    video_path_or_url: str = "",
    topic: str | None = None,
    topic_type: str | None = None,
    save_dir: str | None = None,
    wait_timeout_sec: float | None = None,
    duration_sec: float | None = None,
    fps: float | None = None,
    image_filename: str | None = None,
    video_filename: str | None = None,
    run_mode: str = "foreground",
    monitor_until: str = "duration",
    background: bool = False,
    parallel: bool = False,
    max_duration_sec: float | None = None,
    observation_key: str = "",
    event_name: str = "",
    execution_mode: str = "",
    **kwargs: Any,
) -> ToolResponse:
    del kwargs
    request = request_from_legacy_args(
        source=source,
        summary_instruction=summary_instruction,
        image_path_or_url=image_path_or_url,
        video_path_or_url=video_path_or_url,
        topic=topic,
        topic_type=topic_type,
        save_dir=save_dir,
        wait_timeout_sec=wait_timeout_sec,
        duration_sec=duration_sec,
        fps=fps,
        image_filename=image_filename,
        video_filename=video_filename,
        run_mode=run_mode,
        monitor_until=monitor_until,
        background=background,
        parallel=parallel,
        max_duration_sec=max_duration_sec,
        observation_key=observation_key,
        event_name=event_name,
        execution_mode=execution_mode,
    )
    if request.runtime.run_mode == "background":
        service = await get_default_vision_service()
        job = await service.start_background_request(
            request,
            title=event_name or f"后台视觉任务({request.capability})",
        )
        return text_response(
            "后台视觉任务已启动。"
            f" job_id={job.id} stop_policy={job.request.runtime.stop_policy}"
        )
    return await execute_request_as_tool_response(request)


async def vision_analyze_stream(
    source: str = "current_camera",
    summary_instruction: str = "",
    image_path_or_url: str = "",
    video_path_or_url: str = "",
    topic: str | None = None,
    topic_type: str | None = None,
    save_dir: str | None = None,
    wait_timeout_sec: float | None = None,
    duration_sec: float | None = None,
    fps: float | None = None,
    image_filename: str | None = None,
    video_filename: str | None = None,
    run_mode: str = "foreground",
    monitor_until: str = "duration",
    background: bool = False,
    parallel: bool = False,
    max_duration_sec: float | None = None,
    observation_key: str = "",
    event_name: str = "",
    execution_mode: str = "",
    **kwargs: Any,
) -> AsyncGenerator[ToolResponse, None]:
    yield await vision_analyze(
        source=source,
        summary_instruction=summary_instruction,
        image_path_or_url=image_path_or_url,
        video_path_or_url=video_path_or_url,
        topic=topic,
        topic_type=topic_type,
        save_dir=save_dir,
        wait_timeout_sec=wait_timeout_sec,
        duration_sec=duration_sec,
        fps=fps,
        image_filename=image_filename,
        video_filename=video_filename,
        run_mode=run_mode,
        monitor_until=monitor_until,
        background=background,
        parallel=parallel,
        max_duration_sec=max_duration_sec,
        observation_key=observation_key,
        event_name=event_name,
        execution_mode=execution_mode,
        **kwargs,
    )


async def vision_analyze_until_stop(
    *,
    source: str = "ros_mission",
    summary_instruction: str = "",
    topic: str | None = None,
    topic_type: str | None = None,
    save_dir: str | None = None,
    fps: float | None = None,
    video_filename: str | None = None,
    max_duration_sec: float | None = None,
    monitor_until: str = "manual",
    stop_event: threading.Event | None = None,
) -> ToolResponse:
    """Compatibility helper used by legacy background callers.

    Unlike observe_video_async(), this call waits until stop_event is set
    and returns the final analyzed result directly.
    """
    request = request_from_legacy_args(
        source=source,
        summary_instruction=summary_instruction,
        topic=topic,
        topic_type=topic_type,
        save_dir=save_dir,
        fps=fps,
        video_filename=video_filename,
        run_mode="background",
        monitor_until=monitor_until,
        background=True,
        max_duration_sec=max_duration_sec,
    )
    pipeline = VisionPipeline()
    try:
        result = await pipeline.run(request, stop_event=stop_event)
    except Exception as exc:  # pylint: disable=broad-except
        demo_response = build_demo_mode_missing_publisher_response(request, exc)
        if demo_response is not None:
            logger.info(
                "Using demo-mode vision fallback for legacy request topic=%s error=%s",
                request.source.topic,
                exc,
            )
            return demo_response
        logger.warning("vision_analyze_until_stop failed: %s", exc, exc_info=True)
        return text_response(f"视觉分析失败：{exc}")
    return text_response(result.to_text())


async def analyze_current_camera(
    topic: str | None = None,
    topic_type: str | None = None,
    save_dir: str | None = None,
    wait_timeout_sec: float | None = None,
    image_filename: str | None = None,
    summary_instruction: str = "",
    run_mode: str = "foreground",
    monitor_until: str = "duration",
    background: bool = False,
    parallel: bool = False,
) -> ToolResponse:
    return await vision_analyze(
        source="current_camera",
        summary_instruction=summary_instruction,
        topic=topic,
        topic_type=topic_type,
        save_dir=save_dir,
        wait_timeout_sec=wait_timeout_sec,
        image_filename=image_filename,
        run_mode=run_mode,
        monitor_until=monitor_until,
        background=background,
        parallel=parallel,
    )


async def analyze_current_camera_stream(
    topic: str | None = None,
    topic_type: str | None = None,
    save_dir: str | None = None,
    wait_timeout_sec: float | None = None,
    image_filename: str | None = None,
    summary_instruction: str = "",
    run_mode: str = "foreground",
    monitor_until: str = "duration",
    background: bool = False,
    parallel: bool = False,
) -> AsyncGenerator[ToolResponse, None]:
    yield await analyze_current_camera(
        topic=topic,
        topic_type=topic_type,
        save_dir=save_dir,
        wait_timeout_sec=wait_timeout_sec,
        image_filename=image_filename,
        summary_instruction=summary_instruction,
        run_mode=run_mode,
        monitor_until=monitor_until,
        background=background,
        parallel=parallel,
    )


async def capture_ros_mission(
    topic: str | None = None,
    topic_type: str | None = None,
    save_dir: str | None = None,
    duration_sec: float | None = None,
    fps: float | None = None,
    video_filename: str | None = None,
    summary_instruction: str = "",
    run_mode: str = "foreground",
    monitor_until: str = "duration",
    background: bool = False,
    parallel: bool = False,
    max_duration_sec: float | None = None,
    observation_key: str = "",
    event_name: str = "",
) -> ToolResponse:
    return await vision_analyze(
        source="ros_mission",
        summary_instruction=summary_instruction,
        topic=topic,
        topic_type=topic_type,
        save_dir=save_dir,
        duration_sec=duration_sec,
        fps=fps,
        video_filename=video_filename,
        run_mode=run_mode,
        monitor_until=monitor_until,
        background=background,
        parallel=parallel,
        max_duration_sec=max_duration_sec,
        observation_key=observation_key,
        event_name=event_name,
    )


async def capture_ros_mission_stream(
    topic: str | None = None,
    topic_type: str | None = None,
    save_dir: str | None = None,
    duration_sec: float | None = None,
    fps: float | None = None,
    video_filename: str | None = None,
    summary_instruction: str = "",
    run_mode: str = "foreground",
    monitor_until: str = "duration",
    background: bool = False,
    parallel: bool = False,
    max_duration_sec: float | None = None,
    observation_key: str = "",
    event_name: str = "",
) -> AsyncGenerator[ToolResponse, None]:
    yield await capture_ros_mission(
        topic=topic,
        topic_type=topic_type,
        save_dir=save_dir,
        duration_sec=duration_sec,
        fps=fps,
        video_filename=video_filename,
        summary_instruction=summary_instruction,
        run_mode=run_mode,
        monitor_until=monitor_until,
        background=background,
        parallel=parallel,
        max_duration_sec=max_duration_sec,
        observation_key=observation_key,
        event_name=event_name,
    )


async def summary_video(
    video_path_or_url: str,
    instruction: str = "",
    summary_instruction: str = "",
    run_mode: str = "foreground",
    monitor_until: str = "duration",
) -> ToolResponse:
    effective_instruction = summary_instruction or instruction
    return await vision_analyze(
        source="video",
        video_path_or_url=video_path_or_url,
        summary_instruction=effective_instruction,
        run_mode=run_mode,
        monitor_until=monitor_until,
    )


async def summary_video_stream(
    video_path_or_url: str,
    instruction: str = "",
    summary_instruction: str = "",
    run_mode: str = "foreground",
    monitor_until: str = "duration",
) -> AsyncGenerator[ToolResponse, None]:
    yield await summary_video(
        video_path_or_url=video_path_or_url,
        instruction=instruction,
        summary_instruction=summary_instruction,
        run_mode=run_mode,
        monitor_until=monitor_until,
    )
