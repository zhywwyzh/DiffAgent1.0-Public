
# -*- coding: utf-8 -*-
"""Backward-compatible wrapper for the refactored take_photo API."""
from __future__ import annotations

from typing import AsyncGenerator

from agentscope.tool import ToolResponse

from .vision_analyze import analyze_current_camera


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
