
# -*- coding: utf-8 -*-
"""Pipeline layer that stitches the five vision layers together."""
from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path
from typing import Awaitable, Callable

from .capture import capture_request_blocking
from .media import assemble_media_asset, prepare_run_dir, write_manifest
from .models import VisionRequest, VisionResult
from .semantic import analyze_media
from .settings import ResolvedVisionSettings, load_vision_settings

logger = logging.getLogger(__name__)

StageCallback = Callable[[str, str], Awaitable[None] | None]


class VisionPipeline:
    """Execute one normalized vision request through all layers."""

    def __init__(
        self,
        settings: ResolvedVisionSettings | None = None,
    ) -> None:
        self._settings = settings or load_vision_settings()

    async def _notify(
        self,
        callback: StageCallback | None,
        stage: str,
        detail: str,
    ) -> None:
        if callback is None:
            return
        result = callback(stage, detail)
        if asyncio.iscoroutine(result):
            await result

    async def run(
        self,
        request: VisionRequest,
        *,
        stop_event: threading.Event | None = None,
        stage_callback: StageCallback | None = None,
    ) -> VisionResult:
        run_dir = prepare_run_dir(request.capture.save_dir)
        manifest_path = str(run_dir / "manifest.json")
        try:
            await self._notify(stage_callback, "capturing", "开始采集视觉数据。")
            capture_bundle = await asyncio.to_thread(
                capture_request_blocking,
                request,
                run_dir,
                self._settings,
                stop_event,
            )

            await self._notify(stage_callback, "assembling", "开始归一化媒体表示。")
            media = await asyncio.to_thread(
                assemble_media_asset,
                capture_bundle,
                request,
                run_dir,
                self._settings,
            )
            media.manifest_path = manifest_path

            manifest_payload = {
                "request": request.model_dump(mode="json"),
                "capture": capture_bundle.model_dump(mode="json"),
                "media": media.model_dump(mode="json"),
                "status": "assembling",
            }
            manifest_path = await asyncio.to_thread(
                write_manifest,
                run_dir,
                manifest_payload,
            )

            await self._notify(stage_callback, "analyzing", "开始调用视觉模型分析。")
            analysis, analysis_artifacts = await analyze_media(
                media,
                request,
                self._settings,
                run_dir,
            )

            manifest_payload.update(
                {
                    "analysis": {
                        "state": analysis.state.model_dump(mode="json"),
                        "raw_text": analysis.raw_text,
                        "model": analysis.model,
                    },
                    "status": "completed",
                    "artifacts": analysis_artifacts,
                }
            )
            await asyncio.to_thread(
                write_manifest,
                run_dir,
                manifest_payload,
            )

            return VisionResult(
                request_id=request.request_id,
                capability=request.capability,
                status="completed",
                source=request.source,
                media=media,
                analysis=analysis,
                run_dir=str(run_dir),
                artifacts={
                    "manifest_path": manifest_path,
                    **analysis_artifacts,
                },
            )
        except Exception as exc:  # pylint: disable=broad-except
            logger.exception(
                "Vision pipeline failed: request_id=%s capability=%s",
                request.request_id,
                request.capability,
            )
            error_payload = {
                "request": request.model_dump(mode="json"),
                "status": "failed",
                "error": str(exc),
            }
            try:
                await asyncio.to_thread(write_manifest, run_dir, error_payload)
            except Exception:  # pylint: disable=broad-except
                logger.debug(
                    "Failed to persist error manifest for request_id=%s",
                    request.request_id,
                    exc_info=True,
                )
            raise
