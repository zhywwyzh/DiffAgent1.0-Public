
# -*- coding: utf-8 -*-
"""Backward-compatible wrapper for the refactored video APIs."""
from __future__ import annotations

from typing import AsyncGenerator

from agentscope.tool import ToolResponse

from .vision_analyze import capture_ros_mission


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
