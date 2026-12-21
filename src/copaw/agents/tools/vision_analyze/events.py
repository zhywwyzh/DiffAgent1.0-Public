
# -*- coding: utf-8 -*-
"""Event models and event bus for background vision jobs."""
from __future__ import annotations

import asyncio
import inspect
import logging
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

VisionEventStatus = Literal[
    "started",
    "capturing",
    "assembling",
    "analyzing",
    "result",
    "error",
    "stopped",
]
VisionEventHandler = Callable[["VisionEvent"], Awaitable[None] | None]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class VisionEvent(BaseModel):
    id: str = Field(default_factory=lambda: f"vision_evt_{uuid4().hex}")
    job_id: str
    request_id: str
    capability: str
    title: str
    status: VisionEventStatus = "result"
    chat_id: str = ""
    flight_session_id: str = ""
    step_id: str = ""
    detail: str = ""
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now_iso)


class VisionEventBus:
    """Tiny async publish/subscribe bus for the vision runtime."""

    def __init__(self) -> None:
        self._subscribers: set[VisionEventHandler] = set()
        self._lock = asyncio.Lock()

    async def subscribe(self, handler: VisionEventHandler) -> None:
        async with self._lock:
            self._subscribers.add(handler)

    async def unsubscribe(self, handler: VisionEventHandler) -> None:
        async with self._lock:
            self._subscribers.discard(handler)

    async def publish(self, event: VisionEvent) -> None:
        async with self._lock:
            handlers = list(self._subscribers)

        for handler in handlers:
            try:
                result = handler(event)
                if inspect.isawaitable(result):
                    await result
            except Exception:  # pylint: disable=broad-except
                logger.exception(
                    "Vision event handler failed for event=%s handler=%r",
                    event.id,
                    handler,
                )
