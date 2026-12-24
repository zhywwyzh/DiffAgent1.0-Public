# -*- coding: utf-8 -*-
"""Flight-session API for CoPaw -> VLA task orchestration."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from agentscope.message import TextBlock
from pydantic import BaseModel, Field, field_validator

from ...flight import (
    FlightService,
    FlightSession,
    FlightTaskStep,
)
from ...agents.tools.vision_analyze import analyze_current_camera
from ...translator import translate_texts

router = APIRouter(prefix="/flight", tags=["flight"])


class FlightStepRequest(BaseModel):
    """Create/update request for a single step."""

    task_id: int = Field(
        default=0,
        description=(
            "Task kind. `0=飞行动作`，`1=跟踪动作`，`2=探索动作`，"
            "`4=视觉问答`，`5=工具调用`，`6=地图搜索`，`7=智能导航`。飞行下发使用 DiffExec v1 协议。"
        ),
    )
    string: str = Field(..., min_length=1)
    title: str | None = None
    destination: str | None = None
    tool_name: str | None = None
    tool_input: dict | None = Field(default_factory=dict)
    replan_instruction: str | None = None

    @field_validator("tool_input")
    @classmethod
    def _normalize_tool_input(cls, value: dict | None) -> dict:
        return {} if value is None else value


class CreateFlightSessionRequest(BaseModel):
    """Payload to create a flight session for a chat."""

    title: str = Field(..., min_length=1)
    goal: str = Field(..., min_length=1)
    original_user_query: str | None = None
    steps: list[FlightStepRequest] = Field(default_factory=list, min_length=1)
    auto_advance: bool = True


class ManualRecordingRequest(BaseModel):
    """Payload to start one chat-scoped manual recording session."""

    summary_instruction: str | None = None


class CurrentCameraVqaRequest(BaseModel):
    """Payload for one synchronous current-camera VQA request."""

    question: str = Field(..., min_length=1)
    language: str | None = None

def _normalize_runtime_language(language: str | None) -> str:
    normalized = str(language or "").strip().lower()
    return "zh" if normalized.startswith("zh") else "en"

def _translate_vqa_answer_if_needed(answer: str, language: str | None) -> str:
    normalized_answer = (answer or "").strip()
    if not normalized_answer:
        return ""

    if _normalize_runtime_language(language) != "en":
        return normalized_answer

    try:
        translated = translate_texts(
            [normalized_answer],
            from_lang="zh-CHS",
            to_lang="en",
        )
    except Exception as e:
        return normalized_answer
    candidate = (translated[0] if translated else "") or ""
    return candidate.strip() or normalized_answer

def _extract_tool_response_text(tool_response: object) -> str:
    """Best-effort extraction of text content from ToolResponse-like objects."""
    content = getattr(tool_response, "content", None)
    if not isinstance(content, list):
        return str(tool_response or "").strip()

    parts: list[str] = []
    for block in content:
        if isinstance(block, TextBlock):
            text = str(getattr(block, "text", "") or "").strip()
            if text:
                parts.append(text)
            continue
        text = str(getattr(block, "text", "") or "").strip()
        if text:
            parts.append(text)
    return "\n".join(parts).strip()


def get_flight_service(request: Request) -> FlightService:
    """Return the flight service bound to app state."""
    svc = getattr(request.app.state, "flight_service", None)
    if svc is None:
        raise HTTPException(
            status_code=503,
            detail="Flight service not initialized",
        )
    return svc


@router.get("/topics", response_model=dict)
async def get_topic_info(
    svc: FlightService = Depends(get_flight_service),
) -> dict:
    """Return the configured ROS task/log topics."""
    return svc.topic_info()


@router.get("/chats/{chat_id}/session", response_model=FlightSession | None)
async def get_chat_flight_session(
    chat_id: str,
    svc: FlightService = Depends(get_flight_service),
) -> FlightSession | None:
    """Return the active flight session for a chat."""
    return await svc.get_session(chat_id)


@router.get("/chats/{chat_id}/media-panel", response_model=dict)
async def get_chat_media_panel(
    chat_id: str,
    svc: FlightService = Depends(get_flight_service),
) -> dict:
    """Return the media panel switch and manual recording state."""
    return await svc.get_media_panel_snapshot(chat_id)


@router.post("/chats/{chat_id}/session", response_model=FlightSession)
async def create_chat_flight_session(
    chat_id: str,
    payload: CreateFlightSessionRequest,
    svc: FlightService = Depends(get_flight_service),
) -> FlightSession:
    """Create or replace a chat-scoped flight session."""
    try:
        steps = [
            FlightTaskStep.model_validate(step.model_dump())
            for step in payload.steps
        ]
        return await svc.create_session(
            chat_id,
            original_user_query=payload.original_user_query,
            title=payload.title,
            goal=payload.goal,
            steps=steps,
            auto_advance=payload.auto_advance,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/chats/{chat_id}/session/approve", response_model=FlightSession)
async def approve_chat_flight_session(
    chat_id: str,
    svc: FlightService = Depends(get_flight_service),
) -> FlightSession:
    """Approve and begin executing a chat's flight session."""
    try:
        return await svc.approve_session(chat_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/chats/{chat_id}/session/cancel", response_model=FlightSession)
async def cancel_chat_flight_session(
    chat_id: str,
    svc: FlightService = Depends(get_flight_service),
) -> FlightSession:
    """Cancel a chat's flight session."""
    try:
        return await svc.cancel_session(chat_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/chats/{chat_id}/manual-recording", response_model=dict)
async def get_chat_manual_recording(
    chat_id: str,
    svc: FlightService = Depends(get_flight_service),
) -> dict:
    """Return manual recording state for a chat."""
    return await svc.get_manual_recording_snapshot(chat_id)


@router.post("/chats/{chat_id}/manual-recording/start", response_model=dict)
async def start_chat_manual_recording(
    chat_id: str,
    payload: ManualRecordingRequest | None = None,
    svc: FlightService = Depends(get_flight_service),
) -> dict:
    """Start a chat-scoped manual recording session."""
    try:
        return await svc.start_manual_recording(
            chat_id,
            summary_instruction=(payload.summary_instruction if payload else "") or "",
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/chats/{chat_id}/manual-recording/stop", response_model=dict)
async def stop_chat_manual_recording(
    chat_id: str,
    svc: FlightService = Depends(get_flight_service),
) -> dict:
    """Stop a chat-scoped manual recording session."""
    try:
        return await svc.stop_manual_recording(chat_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/chats/{chat_id}/vqa/current-camera", response_model=dict)
async def ask_current_camera_vqa(
    chat_id: str,
    payload: CurrentCameraVqaRequest,
    svc: FlightService = Depends(get_flight_service),
) -> dict:
    """Run one synchronous current-camera VQA request and return plain text."""
    _ = chat_id
    _ = svc
    try:
        tool_response = await analyze_current_camera(
            summary_instruction=(payload.question or "").strip(),
        )
        answer = _extract_tool_response_text(tool_response)

        translated_answer = _translate_vqa_answer_if_needed(
            answer,
            payload.language,
        )

        return {
            "question": payload.question.strip(),
            "answer": translated_answer,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
