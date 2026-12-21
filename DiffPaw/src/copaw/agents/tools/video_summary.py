
# -*- coding: utf-8 -*-
"""Backward-compatible wrapper for legacy file-video analysis."""
from __future__ import annotations

from typing import AsyncGenerator

from agentscope.tool import ToolResponse

from .vision_analyze import summary_video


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
