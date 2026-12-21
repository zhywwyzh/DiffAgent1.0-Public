
# -*- coding: utf-8 -*-
"""Configuration loading for the refactored vision subsystem."""
from __future__ import annotations

import os

from pydantic import BaseModel

from ....config import load_config
from ....providers import get_active_llm_config


class VisionLLMSettings(BaseModel):
    enabled: bool
    model: str
    base_url: str
    api_key: str
    timeout_sec: int
    temperature: float
    max_file_size_mb: int


class VisionROSSettings(BaseModel):
    default_topic: str
    default_topic_type: str
    current_camera_node_name: str
    video_node_name: str
    subscriber_queue_size: int
    poll_interval_sec: float


class VisionPhotoSettings(BaseModel):
    save_dir: str
    image_filename: str
    wait_timeout_sec: float


class VisionVideoSettings(BaseModel):
    save_dir: str
    video_filename: str
    duration_sec: float
    fps: float


class VisionObservationSettings(BaseModel):
    save_dir: str
    video_filename: str
    fps: float
    stop_policy: str
    max_duration_sec: float
    single_observation_per_key: bool


class VisionPromptSettings(BaseModel):
    photo_instruction: str
    video_instruction: str
    observation_instruction: str
    response_format_instruction: str


class ResolvedVisionSettings(BaseModel):
    llm: VisionLLMSettings
    ros: VisionROSSettings
    photo: VisionPhotoSettings
    video: VisionVideoSettings
    observation: VisionObservationSettings
    prompt: VisionPromptSettings


def _fallback_vision_cfg(cfg) -> object | None:
    tools_cfg = getattr(cfg, "tools", None)
    if tools_cfg is None:
        return None
    return getattr(tools_cfg, "vision", None) or getattr(
        tools_cfg,
        "video_summary",
        None,
    )


def load_vision_settings() -> ResolvedVisionSettings:
    """Load fully resolved vision settings from config/config.py."""
    cfg = load_config()
    active = get_active_llm_config()
    vision_cfg = _fallback_vision_cfg(cfg)
    if vision_cfg is None:
        raise RuntimeError(
            "未找到 tools.vision 配置。请先更新 config/config.py 中的视觉配置。"
        )

    llm_cfg = getattr(vision_cfg, "llm", None) or vision_cfg
    ros_cfg = getattr(vision_cfg, "ros", None)
    photo_cfg = getattr(vision_cfg, "photo", None)
    video_cfg = getattr(vision_cfg, "video", None)
    observation_cfg = getattr(vision_cfg, "observation", None)
    prompt_cfg = getattr(vision_cfg, "prompt", None)

    missing_sections: list[str] = []
    if ros_cfg is None:
        missing_sections.append("tools.vision.ros")
    if photo_cfg is None:
        missing_sections.append("tools.vision.photo")
    if video_cfg is None:
        missing_sections.append("tools.vision.video")
    if observation_cfg is None:
        missing_sections.append("tools.vision.observation")
    if prompt_cfg is None:
        missing_sections.append("tools.vision.prompt")

    if missing_sections:
        joined = ", ".join(missing_sections)
        raise RuntimeError(
            f"视觉配置缺少以下字段：{joined}。请使用新的 config/config.py。"
        )

    active_model = getattr(active, "model", "") or ""
    active_base_url = getattr(active, "base_url", "") or ""
    active_api_key = getattr(active, "api_key", "") or ""

    return ResolvedVisionSettings(
        llm=VisionLLMSettings(
            enabled=bool(getattr(llm_cfg, "enabled", True)),
            model=(getattr(llm_cfg, "model", "") or active_model).strip(),
            base_url=(getattr(llm_cfg, "base_url", "") or active_base_url).strip(),
            api_key=(
                getattr(llm_cfg, "api_key", "")
                or active_api_key
                or os.getenv("OPENAI_API_KEY", "")
            ).strip(),
            timeout_sec=int(getattr(llm_cfg, "timeout_sec", 0) or 0),
            temperature=float(getattr(llm_cfg, "temperature", 0.0) or 0.0),
            max_file_size_mb=int(
                getattr(llm_cfg, "max_file_size_mb", 0) or 0
            ),
        ),
        ros=VisionROSSettings(
            default_topic=str(getattr(ros_cfg, "default_topic", "") or "").strip(),
            default_topic_type=str(
                getattr(ros_cfg, "default_topic_type", "") or ""
            ).strip(),
            current_camera_node_name=str(
                getattr(ros_cfg, "current_camera_node_name", "") or ""
            ).strip(),
            video_node_name=str(
                getattr(ros_cfg, "video_node_name", "") or ""
            ).strip(),
            subscriber_queue_size=int(
                getattr(ros_cfg, "subscriber_queue_size", 0) or 0
            ),
            poll_interval_sec=float(
                getattr(ros_cfg, "poll_interval_sec", 0.0) or 0.0
            ),
        ),
        photo=VisionPhotoSettings(
            save_dir=str(getattr(photo_cfg, "save_dir", "") or "").strip(),
            image_filename=str(
                getattr(photo_cfg, "image_filename", "") or ""
            ).strip(),
            wait_timeout_sec=float(
                getattr(photo_cfg, "wait_timeout_sec", 0.0) or 0.0
            ),
        ),
        video=VisionVideoSettings(
            save_dir=str(getattr(video_cfg, "save_dir", "") or "").strip(),
            video_filename=str(
                getattr(video_cfg, "video_filename", "") or ""
            ).strip(),
            duration_sec=float(
                getattr(video_cfg, "duration_sec", 0.0) or 0.0
            ),
            fps=float(getattr(video_cfg, "fps", 0.0) or 0.0),
        ),
        observation=VisionObservationSettings(
            save_dir=str(
                getattr(observation_cfg, "save_dir", "") or ""
            ).strip(),
            video_filename=str(
                getattr(observation_cfg, "video_filename", "") or ""
            ).strip(),
            fps=float(getattr(observation_cfg, "fps", 0.0) or 0.0),
            stop_policy=str(
                getattr(observation_cfg, "stop_policy", "") or ""
            ).strip(),
            max_duration_sec=float(
                getattr(observation_cfg, "max_duration_sec", 0.0) or 0.0
            ),
            single_observation_per_key=bool(
                getattr(
                    observation_cfg,
                    "single_observation_per_key",
                    True,
                )
            ),
        ),
        prompt=VisionPromptSettings(
            photo_instruction=str(
                getattr(prompt_cfg, "photo_instruction", "") or ""
            ).strip(),
            video_instruction=str(
                getattr(prompt_cfg, "video_instruction", "") or ""
            ).strip(),
            observation_instruction=str(
                getattr(prompt_cfg, "observation_instruction", "") or ""
            ).strip(),
            response_format_instruction=str(
                getattr(prompt_cfg, "response_format_instruction", "") or ""
            ).strip(),
        ),
    )
