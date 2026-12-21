
# -*- coding: utf-8 -*-
"""Service layer that owns concurrency and background job lifecycle."""
from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from .events import VisionEvent, VisionEventBus
from .input import request_from_background_step
from .models import VisionRequest, VisionResult
from .pipeline import VisionPipeline

logger = logging.getLogger(__name__)

_BACKGROUND_VISION_TOOL_NAMES = {
    "observe_video_async",
    "vision_analyze",
    "analyze_current_camera",
    "capture_ros_mission",
    "summary_video",
}


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return False


def is_background_vision_step(
    tool_name: str | None,
    tool_input: dict[str, Any] | None,
) -> bool:
    """Return whether a tool step should run as a non-blocking vision job."""
    normalized_name = str(tool_name or "").strip()
    if normalized_name not in _BACKGROUND_VISION_TOOL_NAMES:
        return False

    payload = dict(tool_input or {})
    normalized_mode = str(
        payload.get("run_mode") or payload.get("execution_mode") or ""
    ).strip().lower()
    if normalized_mode == "background":
        return True

    return _as_bool(payload.get("background")) or _as_bool(payload.get("parallel"))


@dataclass
class BackgroundVisionJob:
    """Runtime state for one background observation task."""

    id: str
    request: VisionRequest
    title: str
    chat_id: str = ""
    flight_session_id: str = ""
    step_id: str = ""
    replan_instruction: str = ""
    stop_event: threading.Event = field(default_factory=threading.Event)
    stop_reason: str = ""
    suppress_result_event: bool = False
    result_future: asyncio.Future[VisionResult] | None = None
    task: asyncio.Task | None = None

    @property
    def observation_key(self) -> str:
        return self.request.runtime.observation_key.strip()


class VisionService:
    """Own foreground/background execution for the vision subsystem."""

    def __init__(self, on_event=None, pipeline: VisionPipeline | None = None) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._event_bus = VisionEventBus()
        self._on_event = on_event
        self._pipeline = pipeline or VisionPipeline()
        self._lock = asyncio.Lock()
        self._started = False
        self._jobs: dict[str, BackgroundVisionJob] = {}
        self._job_ids_by_session: dict[str, set[str]] = {}
        self._job_ids_by_observation: dict[tuple[str, str], str] = {}

    async def start(self) -> None:
        if self._started:
            return
        self._loop = asyncio.get_running_loop()
        if self._on_event is not None:
            await self._event_bus.subscribe(self._on_event)
        self._started = True

    async def stop(self) -> None:
        if not self._started:
            return
        await self.stop_all_jobs(reason="service_stop", wait=True)
        if self._on_event is not None:
            await self._event_bus.unsubscribe(self._on_event)
        self._started = False

    def info(self) -> dict[str, Any]:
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

    async def run_foreground(
        self,
        request: VisionRequest,
    ) -> VisionResult:
        await self.start()
        return await self._pipeline.run(request)

    async def start_background_request(
        self,
        request: VisionRequest,
        *,
        chat_id: str = "",
        flight_session_id: str = "",
        step_id: str = "",
        title: str = "",
        replan_instruction: str = "",
    ) -> BackgroundVisionJob:
        await self.start()
        resolved_title = (
            title.strip()
            or request.runtime.event_name.strip()
            or f"后台视觉任务({request.capability})"
        )

        async with self._lock:
            if request.runtime.observation_key:
                existing_job_id = self._job_ids_by_observation.get(
                    (flight_session_id, request.runtime.observation_key)
                )
                if existing_job_id and existing_job_id in self._jobs:
                    raise RuntimeError(
                        f"Observation session already exists: {request.runtime.observation_key}"
                    )

            job = BackgroundVisionJob(
                id=f"vision_job_{uuid4().hex}",
                request=request,
                title=resolved_title,
                chat_id=chat_id,
                flight_session_id=flight_session_id,
                step_id=step_id,
                replan_instruction=replan_instruction.strip(),
                result_future=asyncio.get_running_loop().create_future(),
            )
            self._jobs[job.id] = job
            self._job_ids_by_session.setdefault(flight_session_id, set()).add(job.id)
            if job.observation_key:
                self._job_ids_by_observation[
                    (flight_session_id, job.observation_key)
                ] = job.id

        job.task = asyncio.create_task(
            self._run_job(job),
            name=f"copaw-vision-{job.id}",
        )

        await self._publish_event(
            VisionEvent(
                job_id=job.id,
                request_id=job.request.request_id,
                capability=job.request.capability,
                title=job.title,
                status="started",
                chat_id=job.chat_id,
                flight_session_id=job.flight_session_id,
                step_id=job.step_id,
                detail=(
                    "后台视觉任务已启动。"
                    f" stop_policy={job.request.runtime.stop_policy}"
                ),
                payload={
                    "request": job.request.model_dump(mode="json"),
                    "replan_instruction": job.replan_instruction or None,
                },
            )
        )
        return job

    async def start_background_job(
        self,
        *,
        chat_id: str,
        flight_session_id: str,
        step,
        tool_input: dict[str, Any] | None = None,
    ) -> BackgroundVisionJob:
        payload = dict(tool_input or getattr(step, "tool_input", {}) or {})
        request = request_from_background_step(
            tool_name=str(getattr(step, "tool_name", "") or "").strip(),
            tool_input=payload,
        )
        title = (
            str(payload.get("event_name") or "").strip()
            or str(getattr(step, "title", "") or "").strip()
            or f"后台视觉任务({request.capability})"
        )
        return await self.start_background_request(
            request,
            chat_id=chat_id,
            flight_session_id=flight_session_id,
            step_id=str(getattr(step, "id", "") or "").strip(),
            title=title,
            replan_instruction=str(
                getattr(step, "replan_instruction", "") or ""
            ).strip(),
        )

    async def finish_observation(
        self,
        *,
        flight_session_id: str,
        observation_key: str | None = None,
        reason: str = "manual_stop",
    ) -> tuple[BackgroundVisionJob, VisionResult]:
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
        result = await result_future
        return job, result

    async def stop_job(
        self,
        job_id: str,
        *,
        reason: str = "manual_stop",
        wait: bool = False,
    ) -> bool:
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
        stop_policy: str | None = None,
        reason: str = "session_end",
        wait: bool = False,
    ) -> int:
        async with self._lock:
            job_ids = list(self._job_ids_by_session.get(flight_session_id, set()))
            matched_jobs = [
                self._jobs[job_id]
                for job_id in job_ids
                if job_id in self._jobs
                and (
                    stop_policy is None
                    or self._jobs[job_id].request.runtime.stop_policy == stop_policy
                )
            ]
            for job in matched_jobs:
                job.stop_reason = reason
                job.stop_event.set()
            tasks = [job.task for job in matched_jobs if job.task is not None]

        if wait and tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        return len(matched_jobs)

    async def stop_all_jobs(
        self,
        *,
        reason: str = "manual_stop",
        wait: bool = False,
    ) -> int:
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
            result = await self._pipeline.run(
                job.request,
                stop_event=job.stop_event,
                stage_callback=lambda stage, detail: self._publish_stage(job, stage, detail),
            )
        except asyncio.CancelledError:
            if job.result_future is not None and not job.result_future.done():
                job.result_future.cancel()
            raise
        except Exception as exc:  # pylint: disable=broad-except
            logger.exception("Background vision job failed: job_id=%s", job.id)
            if job.result_future is not None and not job.result_future.done():
                job.result_future.set_exception(exc)
            if not job.suppress_result_event:
                await self._publish_event(
                    VisionEvent(
                        job_id=job.id,
                        request_id=job.request.request_id,
                        capability=job.request.capability,
                        title=job.title,
                        status="error",
                        chat_id=job.chat_id,
                        flight_session_id=job.flight_session_id,
                        step_id=job.step_id,
                        detail=str(exc),
                        payload={"request": job.request.model_dump(mode="json")},
                    )
                )
        else:
            if job.result_future is not None and not job.result_future.done():
                job.result_future.set_result(result)
            if not job.suppress_result_event:
                await self._publish_event(
                    VisionEvent(
                        job_id=job.id,
                        request_id=job.request.request_id,
                        capability=job.request.capability,
                        title=job.title,
                        status="result",
                        chat_id=job.chat_id,
                        flight_session_id=job.flight_session_id,
                        step_id=job.step_id,
                        detail=job.stop_reason,
                        summary=result.to_text(),
                        payload={
                            "request": job.request.model_dump(mode="json"),
                            "result": result.model_dump(mode="json"),
                        },
                    )
                )
        finally:
            await self._drop_job(job)

    async def _publish_stage(
        self,
        job: BackgroundVisionJob,
        stage: str,
        detail: str,
    ) -> None:
        status = stage if stage in {"capturing", "assembling", "analyzing"} else "started"
        await self._publish_event(
            VisionEvent(
                job_id=job.id,
                request_id=job.request.request_id,
                capability=job.request.capability,
                title=job.title,
                status=status,  # type: ignore[arg-type]
                chat_id=job.chat_id,
                flight_session_id=job.flight_session_id,
                step_id=job.step_id,
                detail=detail,
                payload={"request": job.request.model_dump(mode="json")},
            )
        )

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
                observation_map_key = (
                    job.flight_session_id,
                    job.observation_key,
                )
                if self._job_ids_by_observation.get(observation_map_key) == job.id:
                    self._job_ids_by_observation.pop(observation_map_key, None)

    def _find_observation_job_locked(
        self,
        *,
        flight_session_id: str,
        observation_key: str | None = None,
    ) -> BackgroundVisionJob | None:
        normalized_key = str(observation_key or "").strip()
        if normalized_key:
            job_id = self._job_ids_by_observation.get(
                (flight_session_id, normalized_key)
            )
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
