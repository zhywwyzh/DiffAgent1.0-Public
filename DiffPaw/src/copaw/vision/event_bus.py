# -*- coding: utf-8 -*-
"""Lightweight async event bus for background vision jobs."""
from __future__ import annotations

import asyncio
import inspect
import logging
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

VisionEventStatus = Literal["started", "running", "result", "error", "stopped"]
VisionEventHandler = Callable[["VisionEvent"], Awaitable[None] | None]


def utc_now_iso() -> str:
    """Return an ISO8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


class VisionEvent(BaseModel):
    """Structured event emitted by the parallel VisionService."""

    id: str = Field(default_factory=lambda: f"vision_evt_{uuid4().hex}")
    chat_id: str
    flight_session_id: str
    step_id: str
    job_id: str
    tool_name: str
    source: str
    title: str
    status: VisionEventStatus = "result"
    summary: str = ""
    detail: str = ""
    replan_instruction: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now_iso)


class VisionEventBus:
    """Tiny async publish/subscribe bus used by VisionService."""

    def __init__(self) -> None:
        self._subscribers: set[VisionEventHandler] = set()
        self._lock = asyncio.Lock()

    async def subscribe(self, handler: VisionEventHandler) -> None:
        """Register a new event handler."""
        async with self._lock:
            self._subscribers.add(handler)

    async def unsubscribe(self, handler: VisionEventHandler) -> None:
        """Remove a previously registered event handler."""
        async with self._lock:
            self._subscribers.discard(handler)

    async def publish(self, event: VisionEvent) -> None:
        """Publish one event to all current subscribers."""
        async with self._lock:
            handlers = list(self._subscribers)

        for handler in handlers:
            try:
                result = handler(event)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.exception(
                    "Vision event handler failed for event=%s handler=%r",
                    event.id,
                    handler,
                )
