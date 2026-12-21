
# -*- coding: utf-8 -*-
"""Core data models for the refactored vision subsystem."""
from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

TopicType = Literal["auto", "raw", "compressed"]
SourceKind = Literal["ros_topic", "file_asset"]
MediaKind = Literal["image", "video"]
Capability = Literal["photo", "video", "observation"]
RunMode = Literal["foreground", "background"]
StopPolicy = Literal[
    "duration",
    "manual",
    "session_end",
    "next_non_tool_step_done",
]
VisionStatus = Literal[
    "created",
    "capturing",
    "assembling",
    "analyzing",
    "completed",
    "failed",
    "cancelled",
]


class SourceSpec(BaseModel):
    """Normalized external source for one vision request."""

    kind: SourceKind = "ros_topic"
    topic: str = ""
    topic_type: TopicType = "auto"
    path_or_url: str = ""
    media_kind: MediaKind = "image"


class CaptureSpec(BaseModel):
    """Capture-stage parameters.

    All semantic defaults should come from config, not from this model.
    """

    save_dir: str = ""
    file_name: str = ""
    wait_timeout_sec: float | None = None
    duration_sec: float | None = None
    fps: float | None = None
    max_duration_sec: float | None = None


class RuntimeSpec(BaseModel):
    """Runtime / orchestration parameters."""

    run_mode: RunMode = "foreground"
    stop_policy: StopPolicy = "duration"
    observation_key: str = ""
    event_name: str = ""
    session_id: str = ""
    chat_id: str = ""
    flight_session_id: str = ""
    step_id: str = ""


class VisionRequest(BaseModel):
    """Single vision task request flowing through the pipeline."""

    request_id: str = Field(default_factory=lambda: f"vision_req_{uuid4().hex}")
    capability: Capability
    source: SourceSpec
    summary_instruction: str = ""
    capture: CaptureSpec = Field(default_factory=CaptureSpec)
    runtime: RuntimeSpec = Field(default_factory=RuntimeSpec)


class CaptureBundle(BaseModel):
    """Output of capture layer before media normalization."""

    media_kind: MediaKind
    output_uri: str = ""
    frame_paths: list[str] = Field(default_factory=list)
    frame_count: int = 0
    fps: float | None = None
    started_at: float = 0.0
    ended_at: float = 0.0
    metadata: dict[str, Any] = Field(default_factory=dict)


class MediaAsset(BaseModel):
    """Normalized media representation consumed by semantic layer."""

    kind: MediaKind
    uri: str
    mime_type: str
    frame_count: int | None = None
    fps: float | None = None
    manifest_path: str | None = None


class VisionState(BaseModel):
    """Structured semantic state derived from the media asset."""

    scene: str = ""
    objects: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    temporal_events: list[str] = Field(default_factory=list)
    conclusion: str = ""
    uncertainty: str = ""

    def to_text(self) -> str:
        """Render a readable plain-text summary for chat/tool output."""
        parts: list[str] = []
        if self.scene:
            parts.append(f"场景：{self.scene}")
        if self.objects:
            parts.append("主要对象：" + "；".join(self.objects))
        if self.risks:
            parts.append("潜在风险：" + "；".join(self.risks))
        if self.temporal_events:
            parts.append("时序变化：" + "；".join(self.temporal_events))
        if self.conclusion:
            parts.append(f"结论：{self.conclusion}")
        if self.uncertainty:
            parts.append(f"不确定项：{self.uncertainty}")
        return "\n".join(parts).strip()


class VisionAnalysis(BaseModel):
    """Semantic-layer result."""

    state: VisionState = Field(default_factory=VisionState)
    raw_text: str = ""
    structured_payload: dict[str, Any] = Field(default_factory=dict)
    model: str = ""
    instruction: str = ""

    def to_text(self) -> str:
        structured_text = self.state.to_text()
        if structured_text:
            return structured_text
        if self.raw_text.strip():
            return self.raw_text.strip()
        return ""


class VisionResult(BaseModel):
    """Final pipeline result."""

    request_id: str
    capability: Capability
    status: VisionStatus = "completed"
    source: SourceSpec
    media: MediaAsset | None = None
    analysis: VisionAnalysis | None = None
    run_dir: str = ""
    error: str = ""
    job_id: str = ""
    artifacts: dict[str, str] = Field(default_factory=dict)

    def to_text(self) -> str:
        if self.error:
            return self.error
        if self.analysis is None:
            return "视觉任务已完成，但没有生成分析结果。"
        return self.analysis.to_text()
