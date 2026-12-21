
# -*- coding: utf-8 -*-
"""Input-layer normalization for the refactored vision subsystem."""
from __future__ import annotations

from typing import Any

from .models import (
    CaptureSpec,
    RuntimeSpec,
    SourceSpec,
    StopPolicy,
    TopicType,
    VisionRequest,
)
from .settings import ResolvedVisionSettings, load_vision_settings

_LEGACY_SOURCE_ALIASES = {
    "camera": "current_camera",
    "current_frame": "current_camera",
    "mission": "ros_mission",
}
_LEGACY_ALLOWED_SOURCES = {
    "current_camera",
    "ros_mission",
    "image",
    "video",
}
_STOP_POLICY_ALIASES = {
    "": "duration",
    "blocking": "duration",
    "duration": "duration",
    "manual": "manual",
    "manual_stop": "manual",
    "session_end": "session_end",
    "session_finished": "session_end",
    "flight_end": "session_end",
    "mission_end": "session_end",
    "step_done": "next_non_tool_step_done",
    "next_step_done": "next_non_tool_step_done",
    "next_non_tool_step_done": "next_non_tool_step_done",
    "next_flight_step_done": "next_non_tool_step_done",
}

def resolve_topic_type(topic: str, topic_type: str | None) -> str:
    from .settings import get_settings

    settings = get_settings()

    # 1️⃣ 如果系统内部显式指定（不是LLM传的）
    if topic_type in ("raw", "compressed"):
        return topic_type

    # 2️⃣ 自动推断（最关键）
    if topic.endswith("/compressed"):
        return "compressed"

    # 3️⃣ fallback config
    return settings.ros.default_topic_type

def _load_settings(settings: ResolvedVisionSettings | None) -> ResolvedVisionSettings:
    return settings or load_vision_settings()


def normalize_stop_policy(value: str | None) -> StopPolicy:
    normalized = (value or "").strip().lower()
    normalized = _STOP_POLICY_ALIASES.get(normalized, normalized)
    if normalized not in {
        "duration",
        "manual",
        "session_end",
        "next_non_tool_step_done",
    }:
        raise ValueError(f"不支持的 stop_policy={value!r}")
    return normalized  # type: ignore[return-value]


def is_background_run(
    *,
    run_mode: str | None = None,
    background: bool = False,
    parallel: bool = False,
    execution_mode: str | None = None,
) -> bool:
    normalized_mode = (run_mode or execution_mode or "").strip().lower()
    if normalized_mode == "background":
        return True
    return bool(background or parallel)


def build_ros_source(
    *,
    topic: str,
    topic_type: TopicType,
) -> SourceSpec:
    return SourceSpec(
        kind="ros_topic",
        topic=topic,
        topic_type=topic_type,
    )


def build_file_source(
    *,
    path_or_url: str,
    media_kind: str,
) -> SourceSpec:
    normalized_media_kind = (media_kind or "").strip().lower()
    if normalized_media_kind not in {"image", "video"}:
        raise ValueError(f"不支持的 media_kind={media_kind!r}")
    return SourceSpec(
        kind="file_asset",
        path_or_url=path_or_url,
        media_kind=normalized_media_kind,  # type: ignore[arg-type]
    )


def build_photo_request(
    *,
    summary_instruction: str = "",
    topic: str | None = None,
    topic_type: TopicType | None = None,
    save_dir: str | None = None,
    wait_timeout_sec: float | None = None,
    image_filename: str | None = None,
    settings: ResolvedVisionSettings | None = None,
) -> VisionRequest:
    cfg = _load_settings(settings)
    return VisionRequest(
        capability="photo",
        source=build_ros_source(
            topic=topic or cfg.ros.default_topic,
            topic_type=(topic_type or cfg.ros.default_topic_type),  # type: ignore[arg-type]
        ),
        summary_instruction=summary_instruction.strip(),
        capture=CaptureSpec(
            save_dir=save_dir or cfg.photo.save_dir,
            file_name=image_filename or cfg.photo.image_filename,
            wait_timeout_sec=(
                wait_timeout_sec
                if wait_timeout_sec is not None
                else cfg.photo.wait_timeout_sec
            ),
        ),
        runtime=RuntimeSpec(
            run_mode="foreground",
            stop_policy="duration",
        ),
    )


def build_video_request(
    *,
    summary_instruction: str = "",
    topic: str | None = None,
    topic_type: TopicType | None = None,
    save_dir: str | None = None,
    duration_sec: float | None = None,
    fps: float | None = None,
    video_filename: str | None = None,
    settings: ResolvedVisionSettings | None = None,
) -> VisionRequest:
    cfg = _load_settings(settings)
    return VisionRequest(
        capability="video",
        source=build_ros_source(
            topic=topic or cfg.ros.default_topic,
            topic_type=(topic_type or cfg.ros.default_topic_type),  # type: ignore[arg-type]
        ),
        summary_instruction=summary_instruction.strip(),
        capture=CaptureSpec(
            save_dir=save_dir or cfg.video.save_dir,
            file_name=video_filename or cfg.video.video_filename,
            duration_sec=(
                duration_sec if duration_sec is not None else cfg.video.duration_sec
            ),
            fps=fps if fps is not None else cfg.video.fps,
        ),
        runtime=RuntimeSpec(
            run_mode="foreground",
            stop_policy="duration",
        ),
    )


def build_observation_request(
    *,
    summary_instruction: str = "",
    topic: str | None = None,
    topic_type: TopicType | None = None,
    save_dir: str | None = None,
    fps: float | None = None,
    video_filename: str | None = None,
    stop_policy: str | None = None,
    max_duration_sec: float | None = None,
    observation_key: str = "",
    event_name: str = "",
    settings: ResolvedVisionSettings | None = None,
) -> VisionRequest:
    cfg = _load_settings(settings)
    resolved_stop_policy = normalize_stop_policy(
        stop_policy or cfg.observation.stop_policy
    )
    return VisionRequest(
        capability="observation",
        source=build_ros_source(
            topic=topic or cfg.ros.default_topic,
            topic_type=(topic_type or cfg.ros.default_topic_type),  # type: ignore[arg-type]
        ),
        summary_instruction=summary_instruction.strip(),
        capture=CaptureSpec(
            save_dir=save_dir or cfg.observation.save_dir,
            file_name=video_filename or cfg.observation.video_filename,
            fps=fps if fps is not None else cfg.observation.fps,
            max_duration_sec=(
                max_duration_sec
                if max_duration_sec is not None
                else cfg.observation.max_duration_sec
            ),
        ),
        runtime=RuntimeSpec(
            run_mode="background",
            stop_policy=resolved_stop_policy,
            observation_key=observation_key.strip(),
            event_name=event_name.strip(),
        ),
    )


def build_file_image_request(
    *,
    image_path_or_url: str,
    summary_instruction: str = "",
    save_dir: str | None = None,
    image_filename: str | None = None,
    settings: ResolvedVisionSettings | None = None,
) -> VisionRequest:
    cfg = _load_settings(settings)
    return VisionRequest(
        capability="photo",
        source=build_file_source(
            path_or_url=image_path_or_url,
            media_kind="image",
        ),
        summary_instruction=summary_instruction.strip(),
        capture=CaptureSpec(
            save_dir=save_dir or cfg.photo.save_dir,
            file_name=image_filename or cfg.photo.image_filename,
        ),
        runtime=RuntimeSpec(
            run_mode="foreground",
            stop_policy="duration",
        ),
    )


def build_file_video_request(
    *,
    video_path_or_url: str,
    summary_instruction: str = "",
    save_dir: str | None = None,
    video_filename: str | None = None,
    settings: ResolvedVisionSettings | None = None,
) -> VisionRequest:
    cfg = _load_settings(settings)
    return VisionRequest(
        capability="video",
        source=build_file_source(
            path_or_url=video_path_or_url,
            media_kind="video",
        ),
        summary_instruction=summary_instruction.strip(),
        capture=CaptureSpec(
            save_dir=save_dir or cfg.video.save_dir,
            file_name=video_filename or cfg.video.video_filename,
        ),
        runtime=RuntimeSpec(
            run_mode="foreground",
            stop_policy="duration",
        ),
    )


def request_from_legacy_args(
    *,
    source: str = "current_camera",
    summary_instruction: str = "",
    image_path_or_url: str = "",
    video_path_or_url: str = "",
    topic: str | None = None,
    topic_type: TopicType | None = None,
    save_dir: str | None = None,
    wait_timeout_sec: float | None = None,
    duration_sec: float | None = None,
    fps: float | None = None,
    image_filename: str | None = None,
    video_filename: str | None = None,
    run_mode: str | None = None,
    monitor_until: str | None = None,
    background: bool = False,
    parallel: bool = False,
    max_duration_sec: float | None = None,
    observation_key: str = "",
    event_name: str = "",
    execution_mode: str | None = None,
    settings: ResolvedVisionSettings | None = None,
) -> VisionRequest:
    cfg = _load_settings(settings)
    normalized_source = (source or "current_camera").strip().lower()
    normalized_source = _LEGACY_SOURCE_ALIASES.get(
        normalized_source,
        normalized_source,
    )
    if normalized_source not in _LEGACY_ALLOWED_SOURCES:
        raise ValueError(f"不支持的 source={source!r}")

    background_run = is_background_run(
        run_mode=run_mode,
        background=background,
        parallel=parallel,
        execution_mode=execution_mode,
    )

    if normalized_source == "current_camera":
        request = build_photo_request(
            summary_instruction=summary_instruction,
            topic=topic,
            topic_type=topic_type,
            save_dir=save_dir,
            wait_timeout_sec=wait_timeout_sec,
            image_filename=image_filename,
            settings=cfg,
        )
        if background_run:
            request.runtime.run_mode = "background"
            request.runtime.stop_policy = normalize_stop_policy(
                monitor_until or "manual"
            )
            request.runtime.observation_key = observation_key.strip()
            request.runtime.event_name = event_name.strip()
        return request

    if normalized_source == "ros_mission":
        if background_run:
            return build_observation_request(
                summary_instruction=summary_instruction,
                topic=topic,
                topic_type=topic_type,
                save_dir=save_dir,
                fps=fps,
                video_filename=video_filename,
                stop_policy=monitor_until,
                max_duration_sec=max_duration_sec,
                observation_key=observation_key,
                event_name=event_name,
                settings=cfg,
            )
        return build_video_request(
            summary_instruction=summary_instruction,
            topic=topic,
            topic_type=topic_type,
            save_dir=save_dir,
            duration_sec=duration_sec,
            fps=fps,
            video_filename=video_filename,
            settings=cfg,
        )

    if normalized_source == "image":
        return build_file_image_request(
            image_path_or_url=image_path_or_url,
            summary_instruction=summary_instruction,
            save_dir=save_dir,
            image_filename=image_filename,
            settings=cfg,
        )

    return build_file_video_request(
        video_path_or_url=video_path_or_url,
        summary_instruction=summary_instruction,
        save_dir=save_dir,
        video_filename=video_filename,
        settings=cfg,
    )


def request_from_background_step(
    *,
    tool_name: str,
    tool_input: dict[str, Any] | None = None,
    settings: ResolvedVisionSettings | None = None,
) -> VisionRequest:
    payload = dict(tool_input or {})
    normalized_tool_name = (tool_name or "").strip()
    source = str(payload.get("source") or "").strip().lower()
    if not source:
        if normalized_tool_name == "analyze_current_camera":
            source = "current_camera"
        elif normalized_tool_name == "capture_ros_mission":
            source = "ros_mission"
        elif normalized_tool_name == "summary_video":
            source = "video"
        elif normalized_tool_name == "observe_video_async":
            source = "ros_mission"
        else:
            source = "current_camera"

    if normalized_tool_name == "observe_video_async":
        return build_observation_request(
            summary_instruction=str(
                payload.get("summary_instruction") or ""
            ).strip(),
            topic=payload.get("topic"),
            topic_type=payload.get("topic_type"),
            save_dir=payload.get("save_dir"),
            fps=payload.get("fps"),
            video_filename=payload.get("video_filename"),
            stop_policy=payload.get("monitor_until"),
            max_duration_sec=payload.get("max_duration_sec"),
            observation_key=str(
                payload.get("observation_key") or ""
            ).strip(),
            event_name=str(payload.get("event_name") or "").strip(),
            settings=settings,
        )

    return request_from_legacy_args(
        source=source,
        summary_instruction=str(
            payload.get("summary_instruction") or ""
        ).strip(),
        image_path_or_url=str(
            payload.get("image_path_or_url") or payload.get("image_path") or ""
        ).strip(),
        video_path_or_url=str(
            payload.get("video_path_or_url") or payload.get("video_path") or ""
        ).strip(),
        topic=payload.get("topic"),
        topic_type=payload.get("topic_type"),
        save_dir=payload.get("save_dir"),
        wait_timeout_sec=payload.get("wait_timeout_sec"),
        duration_sec=payload.get("duration_sec"),
        fps=payload.get("fps"),
        image_filename=payload.get("image_filename"),
        video_filename=payload.get("video_filename"),
        run_mode=payload.get("run_mode"),
        monitor_until=payload.get("monitor_until"),
        background=bool(payload.get("background")),
        parallel=bool(payload.get("parallel")),
        max_duration_sec=payload.get("max_duration_sec"),
        observation_key=str(payload.get("observation_key") or "").strip(),
        event_name=str(payload.get("event_name") or "").strip(),
        execution_mode=payload.get("execution_mode"),
        settings=settings,
    )
