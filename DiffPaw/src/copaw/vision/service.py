# -*- coding: utf-8 -*-
"""Background parallel vision service for CoPaw flight sessions."""
from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from ..agents.tools.vision_analyze import (
    extract_vision_failure_message,
    vision_analyze,
    vision_analyze_until_stop,
)
from ..agents.tools.vision_analyze.settings import load_vision_settings
from .event_bus import VisionEvent, VisionEventBus

logger = logging.getLogger(__name__)

_BACKGROUND_VISION_TOOL_NAMES = {
    "vision_analyze",
    "analyze_current_camera",
    "capture_ros_mission",
    "summary_video",
}
_DEFAULT_BACKGROUND_SAVE_DIR = "./data/vision_background"
_DEFAULT_MONITOR_UNTIL = "session_end"


def _default_vision_topic_config() -> tuple[str, str]:
    try:
        settings = load_vision_settings()
    except Exception:
        logger.debug(
            "Failed to load vision settings for background job defaults",
            exc_info=True,
        )
        return "/camera/color/image_raw", "auto"

    topic = str(settings.ros.default_topic or "").strip() or "/camera/color/image_raw"
    topic_type = str(settings.ros.default_topic_type or "").strip() or "auto"
    return topic, topic_type


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return False


def _as_float(value: object, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _normalize_source(tool_name: str, tool_input: dict[str, Any]) -> str:
    source = str(tool_input.get("source") or "").strip().lower()
    if source:
        return source
    if tool_name == "analyze_current_camera":
        return "current_camera"
    if tool_name == "capture_ros_mission":
        return "ros_mission"
    if tool_name == "summary_video":
        return "video"
    return "current_camera"


def _normalize_stop_policy(value: object) -> str:
    normalized = str(value or "").strip().lower()
    aliases = {
        "": _DEFAULT_MONITOR_UNTIL,
        "session_finished": "session_end",
        "flight_end": "session_end",
        "mission_end": "session_end",
        "step_done": "next_non_tool_step_done",
        "next_step_done": "next_non_tool_step_done",
        "next_flight_step_done": "next_non_tool_step_done",
    }
    return aliases.get(normalized, normalized or _DEFAULT_MONITOR_UNTIL)


def _normalize_observation_key(value: object) -> str:
    return str(value or "").strip()


def is_background_vision_step(
    tool_name: str | None,
    tool_input: dict[str, Any] | None,
) -> bool:
    """Return whether a tool step should run as a non-blocking vision job."""
    normalized_name = str(tool_name or "").strip()
    if normalized_name not in _BACKGROUND_VISION_TOOL_NAMES:
        return False

    payload = dict(tool_input or {})
    run_mode = str(
        payload.get("run_mode") or payload.get("execution_mode") or ""
    ).strip().lower()
    if run_mode == "background":
        return True

    return _as_bool(payload.get("background")) or _as_bool(payload.get("parallel"))


@dataclass
class BackgroundVisionJob:
    """Runtime state for one parallel vision job."""

    id: str
    chat_id: str
    flight_session_id: str
    step_id: str
    tool_name: str
    source: str
    title: str
    tool_input: dict[str, Any] = field(default_factory=dict)
    replan_instruction: str = ""
    observation_key: str = ""
    stop_policy: str = _DEFAULT_MONITOR_UNTIL
    max_duration_sec: float = 0.0
    stop_event: threading.Event = field(default_factory=threading.Event)
    stop_reason: str = ""
    suppress_result_event: bool = False
    result_future: asyncio.Future[str] | None = None
    task: asyncio.Task | None = None


class VisionService:
    """Run long-lived perception jobs in parallel with flight execution."""

    def __init__(self, on_event=None) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._event_bus = VisionEventBus()
        self._on_event = on_event
        self._lock = asyncio.Lock()
        self._jobs: dict[str, BackgroundVisionJob] = {}
        self._job_ids_by_session: dict[str, set[str]] = {}
        self._job_ids_by_observation: dict[tuple[str, str], str] = {}

    async def start(self) -> None:
        """Bind to the running loop and subscribe the main event sink."""
        self._loop = asyncio.get_running_loop()
        if self._on_event is not None:
            await self._event_bus.subscribe(self._on_event)

    async def stop(self) -> None:
        """Request every running job to stop and wait for cleanup."""
        await self.stop_all_jobs(reason="service_stop", wait=True)
        if self._on_event is not None:
            await self._event_bus.unsubscribe(self._on_event)

    def info(self) -> dict[str, Any]:
        """Return a small runtime snapshot for observability/debugging."""
        return {
            "active_job_count": len(self._jobs),
            "sessions_with_jobs": {
                session_id: len(job_ids)
                for session_id, job_ids in self._job_ids_by_session.items()
                if job_ids
            },
            "observation_sessions": {
                f"{session_id}:{observation_key}": job_id
                for (session_id, observation_key), job_id in self._job_ids_by_observation.items()
            },
        }

    async def start_background_job(
        self,
        *,
        chat_id: str,
        flight_session_id: str,
        step,
        tool_input: dict[str, Any] | None = None,
    ) -> BackgroundVisionJob:
        """Start one non-blocking vision job and return its runtime handle."""
        payload = dict(tool_input or getattr(step, "tool_input", {}) or {})
        tool_name = str(getattr(step, "tool_name", "") or "vision_analyze").strip()
        source = _normalize_source(tool_name, payload)
        payload.setdefault("source", source)
        stop_policy = _normalize_stop_policy(payload.get("monitor_until"))
        max_duration_sec = _as_float(payload.get("max_duration_sec"), 0.0)
        observation_key = _normalize_observation_key(payload.get("observation_key"))
        title = (
            str(payload.get("event_name") or "").strip()
            or str(getattr(step, "title", "") or "").strip()
            or f"并行视觉任务({source})"
        )

        async with self._lock:
            if observation_key:
                existing_job_id = self._job_ids_by_observation.get(
                    (flight_session_id, observation_key)
                )
                if existing_job_id and existing_job_id in self._jobs:
                    raise RuntimeError(
                        f"Observation session already exists: {observation_key}"
                    )

        job = BackgroundVisionJob(
            id=f"vision_job_{uuid4().hex}",
            chat_id=chat_id,
            flight_session_id=flight_session_id,
            step_id=str(getattr(step, "id", "") or "").strip(),
            tool_name=tool_name,
            source=source,
            title=title,
            tool_input=payload,
            replan_instruction=str(getattr(step, "replan_instruction", "") or "").strip(),
            observation_key=observation_key,
            stop_policy=stop_policy,
            max_duration_sec=max_duration_sec,
            result_future=asyncio.get_running_loop().create_future(),
        )

        async with self._lock:
            self._jobs[job.id] = job
            self._job_ids_by_session.setdefault(flight_session_id, set()).add(job.id)
            if observation_key:
                self._job_ids_by_observation[(flight_session_id, observation_key)] = job.id

        job.task = asyncio.create_task(
            self._run_job(job),
            name=f"copaw-vision-{job.id}",
        )

        await self._publish_event(
            VisionEvent(
                chat_id=job.chat_id,
                flight_session_id=job.flight_session_id,
                step_id=job.step_id,
                job_id=job.id,
                tool_name=job.tool_name,
                source=job.source,
                title=job.title,
                status="started",
                detail=(
                    "后台视觉任务已启动，后续飞行步骤会继续执行。"
                    f" 停止条件: {job.stop_policy}"
                ),
                replan_instruction=job.replan_instruction,
                payload={
                    "tool_input": job.tool_input,
                    "stop_policy": job.stop_policy,
                    "observation_key": job.observation_key or None,
                    "max_duration_sec": (
                        job.max_duration_sec if job.max_duration_sec > 0 else None
                    ),
                },
            )
        )
        return job

    async def finish_observation(
        self,
        *,
        flight_session_id: str,
        observation_key: str | None = None,
        reason: str = "manual_stop",
    ) -> tuple[BackgroundVisionJob, str]:
        """Stop one explicit observation session and return its final summary."""
        async with self._lock:
            job = self._find_observation_job_locked(
                flight_session_id=flight_session_id,
                observation_key=observation_key,
            )
            if job is None:
                raise RuntimeError("No active observation session matched the request.")

            job.stop_reason = reason
            job.suppress_result_event = True
            job.stop_event.set()
            result_future = job.result_future
            task = job.task

        if task is not None and not task.done():
            await asyncio.gather(task, return_exceptions=True)
        if result_future is None:
            raise RuntimeError("Observation session did not expose a result future.")
        summary = await result_future
        return job, summary

    async def stop_job(
        self,
        job_id: str,
        *,
        reason: str = "manual_stop",
        wait: bool = False,
    ) -> bool:
        """Request one background job to stop."""
        async with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            job.stop_reason = reason
            job.stop_event.set()
            task = job.task

        if wait and task is not None and not task.done():
            await asyncio.gather(task, return_exceptions=True)
        return True

    async def stop_jobs_for_session(
        self,
        flight_session_id: str,
        *,
        monitor_until: str | None = None,
        reason: str = "session_end",
        wait: bool = False,
    ) -> int:
        """Request every matching job in one session to stop."""
        normalized_monitor = _normalize_stop_policy(monitor_until) if monitor_until else None
        async with self._lock:
            job_ids = list(self._job_ids_by_session.get(flight_session_id, set()))
            tasks = [
                self._jobs[job_id].task
                for job_id in job_ids
                if job_id in self._jobs
                and (
                    normalized_monitor is None
                    or self._jobs[job_id].stop_policy == normalized_monitor
                )
            ]
            matched_job_ids = [
                job_id
                for job_id in job_ids
                if job_id in self._jobs
                and (
                    normalized_monitor is None
                    or self._jobs[job_id].stop_policy == normalized_monitor
                )
            ]
            for job_id in matched_job_ids:
                job = self._jobs[job_id]
                job.stop_reason = reason
                job.stop_event.set()

        if wait and tasks:
            await asyncio.gather(*[task for task in tasks if task is not None], return_exceptions=True)
        return len(matched_job_ids)

    async def stop_all_jobs(
        self,
        *,
        reason: str = "manual_stop",
        wait: bool = False,
    ) -> int:
        """Stop all active jobs."""
        async with self._lock:
            session_ids = list(self._job_ids_by_session.keys())
        count = 0
        for session_id in session_ids:
            count += await self.stop_jobs_for_session(
                session_id,
                reason=reason,
                wait=wait,
            )
        return count

    async def _run_job(self, job: BackgroundVisionJob) -> None:
        try:
            summary = await self._execute_job(job)
        except asyncio.CancelledError:
            if job.result_future is not None and not job.result_future.done():
                job.result_future.cancel()
            raise
        except Exception as exc:
            logger.exception("Background vision job failed: job_id=%s", job.id)
            if job.result_future is not None and not job.result_future.done():
                job.result_future.set_exception(exc)
            if not job.suppress_result_event:
                await self._publish_event(
                    VisionEvent(
                        chat_id=job.chat_id,
                        flight_session_id=job.flight_session_id,
                        step_id=job.step_id,
                        job_id=job.id,
                        tool_name=job.tool_name,
                        source=job.source,
                        title=job.title,
                        status="error",
                        detail=str(exc),
                        replan_instruction=job.replan_instruction,
                        payload={
                            "tool_input": job.tool_input,
                            "stop_policy": job.stop_policy,
                            "observation_key": job.observation_key or None,
                        },
                    )
                )
        else:
            if job.result_future is not None and not job.result_future.done():
                job.result_future.set_result(summary)
            if not job.suppress_result_event:
                await self._publish_event(
                    VisionEvent(
                        chat_id=job.chat_id,
                        flight_session_id=job.flight_session_id,
                        step_id=job.step_id,
                        job_id=job.id,
                        tool_name=job.tool_name,
                        source=job.source,
                        title=job.title,
                        status="result",
                        summary=summary,
                        detail=job.stop_reason,
                        replan_instruction=job.replan_instruction,
                        payload={
                            "tool_input": job.tool_input,
                            "stop_policy": job.stop_policy,
                            "stopped": job.stop_event.is_set(),
                            "stop_reason": job.stop_reason,
                            "observation_key": job.observation_key or None,
                        },
                    )
                )
        finally:
            await self._drop_job(job)

    async def _execute_job(self, job: BackgroundVisionJob) -> str:
        payload = dict(job.tool_input)
        payload.setdefault(
            "save_dir",
            f"{_DEFAULT_BACKGROUND_SAVE_DIR}/{job.flight_session_id}",
        )
        payload.setdefault("source", job.source)
        default_topic, default_topic_type = _default_vision_topic_config()

        if job.source == "ros_mission":
            payload.setdefault("video_filename", f"{job.id}.mp4")
            payload.setdefault("run_mode", "background")
            payload.setdefault("monitor_until", job.stop_policy)
            payload.setdefault("background", True)
            payload.setdefault("parallel", True)
            payload.setdefault("duration_sec", 0.0)
            if job.max_duration_sec > 0 and _as_float(payload.get("max_duration_sec"), 0.0) <= 0:
                payload["max_duration_sec"] = job.max_duration_sec
            response = await vision_analyze_until_stop(
                summary_instruction=str(payload.get("summary_instruction") or "").strip(),
                topic=str(payload.get("topic") or default_topic),
                topic_type=str(payload.get("topic_type") or default_topic_type),
                save_dir=str(payload.get("save_dir") or _DEFAULT_BACKGROUND_SAVE_DIR),
                fps=_as_float(payload.get("fps"), 0.0),
                video_filename=str(payload.get("video_filename") or f"{job.id}.mp4"),
                max_duration_sec=_as_float(payload.get("max_duration_sec"), 0.0),
                stop_event=job.stop_event,
                monitor_until=job.stop_policy,
            )
        else:
            response = await vision_analyze(**payload)

        summary = self._tool_response_to_text(response)
        failure_message = extract_vision_failure_message(summary)
        if failure_message is not None:
            raise RuntimeError(failure_message)
        return summary

    async def _publish_event(self, event: VisionEvent) -> None:
        await self._event_bus.publish(event)

    async def _drop_job(self, job: BackgroundVisionJob) -> None:
        async with self._lock:
            self._jobs.pop(job.id, None)
            session_jobs = self._job_ids_by_session.get(job.flight_session_id)
            if session_jobs is not None:
                session_jobs.discard(job.id)
                if not session_jobs:
                    self._job_ids_by_session.pop(job.flight_session_id, None)
            if job.observation_key:
                observation_map_key = (job.flight_session_id, job.observation_key)
                if self._job_ids_by_observation.get(observation_map_key) == job.id:
                    self._job_ids_by_observation.pop(observation_map_key, None)

    def _find_observation_job_locked(
        self,
        *,
        flight_session_id: str,
        observation_key: str | None = None,
    ) -> BackgroundVisionJob | None:
        normalized_key = _normalize_observation_key(observation_key)
        if normalized_key:
            job_id = self._job_ids_by_observation.get((flight_session_id, normalized_key))
            if not job_id:
                return None
            return self._jobs.get(job_id)

        candidate_jobs = [
            self._jobs[job_id]
            for job_id in self._job_ids_by_session.get(flight_session_id, set())
            if job_id in self._jobs and self._jobs[job_id].observation_key
        ]
        if len(candidate_jobs) == 1:
            return candidate_jobs[0]
        if not candidate_jobs:
            return None
        raise RuntimeError(
            "Multiple active observation sessions exist; observation_key is required."
        )

    @staticmethod
    def _tool_response_to_text(response) -> str:
        parts: list[str] = []
        for block in getattr(response, "content", []) or []:
            if isinstance(block, dict):
                if block.get("type") == "text" and block.get("text"):
                    parts.append(str(block["text"]))
                continue
            if getattr(block, "type", None) == "text":
                text = getattr(block, "text", "")
                if text:
                    parts.append(str(text))
        return "\n".join(parts).strip() or "Background vision task completed"
