# -*- coding: utf-8 -*-
"""Chat management API."""
from __future__ import annotations
import json

from typing import Optional
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from agentscope.session import JSONSession
from agentscope.memory import InMemoryMemory
from agentscope_runtime.engine.schemas.agent_schemas import Message, MessageType
from pydantic import BaseModel, Field

from .manager import ChatManager
from .models import (
    ChatSpec,
    ChatHistory,
)
from .planning import (
    PendingPlan,
    build_history_messages_for_pending_plan,
)
from .utils import agentscope_msg_to_message


router = APIRouter(prefix="/chats", tags=["chats"])


def _extract_approval_request_id(message: Message) -> str | None:
    """Extract approval request ID from an MCP approval request message."""
    if getattr(message, "type", None) != MessageType.MCP_APPROVAL_REQUEST:
        return None

    for content in getattr(message, "content", None) or []:
        data = getattr(content, "data", None)
        if not isinstance(data, dict):
            continue
        approval_request_id = data.get("approval_request_id") or data.get("id")
        if approval_request_id:
            return str(approval_request_id)
    return None


def _apply_latest_plan_approval_status(messages: list[Message]) -> list[Message]:
    """Overlay the latest approval status onto earlier approval request messages.

    A planning interaction can leave behind the originally streamed
    `pending` approval card in session memory while the resolved plan state
    is later archived in chat metadata. When chat history is reloaded, both
    versions may coexist. This pass makes the latest archived status the
    source of truth for every message with the same approval_request_id.
    """
    latest_status_by_request_id: dict[str, str] = {}

    for message in messages:
        approval_request_id = _extract_approval_request_id(message)
        if not approval_request_id:
            continue
        for content in getattr(message, "content", None) or []:
            data = getattr(content, "data", None)
            if not isinstance(data, dict):
                continue
            status = data.get("status")
            if status:
                latest_status_by_request_id[approval_request_id] = str(status)

    if not latest_status_by_request_id:
        return messages

    updated_messages: list[Message] = []
    for message in messages:
        approval_request_id = _extract_approval_request_id(message)
        if not approval_request_id:
            updated_messages.append(message)
            continue

        latest_status = latest_status_by_request_id.get(approval_request_id)
        if not latest_status:
            updated_messages.append(message)
            continue

        next_content = []
        changed = False
        for content in getattr(message, "content", None) or []:
            data = getattr(content, "data", None)
            if not isinstance(data, dict):
                next_content.append(content)
                continue

            current_status = data.get("status")
            if current_status == latest_status:
                next_content.append(content)
                continue

            changed = True
            next_content.append(
                content.model_copy(
                    update={
                        "data": {
                            **data,
                            "status": latest_status,
                        },
                    },
                ),
            )

        updated_messages.append(
            message.model_copy(update={"content": next_content})
            if changed
            else message
        )

    return updated_messages


def _dedupe_messages_keep_last(messages: list[Message]) -> list[Message]:
    """De-duplicate messages by id while keeping the last occurrence."""
    seen_ids: set[str] = set()
    dedup_reversed: list[Message] = []

    for message in reversed(messages):
        message_id = str(getattr(message, "id", "") or "").strip()
        if message_id and message_id in seen_ids:
            continue
        if message_id:
            seen_ids.add(message_id)
        dedup_reversed.append(message)

    dedup_reversed.reverse()
    return dedup_reversed


class ChatMetaPatchRequest(BaseModel):
    """Partial update payload for chat metadata."""

    meta: dict = Field(default_factory=dict)


def get_chat_manager(request: Request) -> ChatManager:
    """Get the chat manager from app state.

    Args:
        request: FastAPI request object

    Returns:
        ChatManager instance

    Raises:
        HTTPException: If manager is not initialized
    """
    mgr = getattr(request.app.state, "chat_manager", None)
    if mgr is None:
        raise HTTPException(
            status_code=503,
            detail="Chat manager not initialized",
        )
    return mgr


def get_session(request: Request) -> JSONSession:
    """Get the session from app state.

    Args:
        request: FastAPI request object

    Returns:
        JSONSession instance

    Raises:
        HTTPException: If session is not initialized
    """
    runner = getattr(request.app.state, "runner", None)
    if runner is None:
        raise HTTPException(
            status_code=503,
            detail="Session not initialized",
        )
    return runner.session


@router.get("", response_model=list[ChatSpec])
async def list_chats(
    user_id: Optional[str] = Query(None, description="Filter by user ID"),
    channel: Optional[str] = Query(None, description="Filter by channel"),
    mgr: ChatManager = Depends(get_chat_manager),
):
    """List all chats with optional filters.

    Args:
        user_id: Optional user ID to filter chats
        channel: Optional channel name to filter chats
        mgr: Chat manager dependency
    """
    return await mgr.list_chats(user_id=user_id, channel=channel)


@router.post("", response_model=ChatSpec)
async def create_chat(
    request: ChatSpec,
    mgr: ChatManager = Depends(get_chat_manager),
):
    """Create a new chat.

    Server generates chat_id (UUID) automatically.

    Args:
        request: Chat creation request
        mgr: Chat manager dependency

    Returns:
        Created chat spec with UUID
    """
    chat_id = str(uuid4())
    spec = ChatSpec(
        id=chat_id,
        name=request.name,
        session_id=request.session_id,
        user_id=request.user_id,
        channel=request.channel,
        meta=request.meta,
    )
    return await mgr.create_chat(spec)


@router.post("/batch-delete", response_model=dict)
async def batch_delete_chats(
    chat_ids: list[str],
    mgr: ChatManager = Depends(get_chat_manager),
):
    """Delete chats by chat IDs.

    Args:
        chat_ids: List of chat IDs
        mgr: Chat manager dependency
    Returns:
        True if deleted, False if failed

    """
    deleted = await mgr.delete_chats(chat_ids=chat_ids)
    return {"deleted": deleted}


@router.get("/{chat_id}", response_model=ChatHistory)
async def get_chat(
    chat_id: str,
    mgr: ChatManager = Depends(get_chat_manager),
    session: JSONSession = Depends(get_session),
):
    """Get detailed information about a specific chat by UUID.

    Args:
        chat_id: Chat UUID
        mgr: Chat manager dependency
        session: JSONSession  dependency

    Returns:
        ChatHistory with messages

    Raises:
        HTTPException: If chat not found (404)
    """
    chat_spec = await mgr.get_chat(chat_id)
    if not chat_spec:
        raise HTTPException(
            status_code=404,
            detail=f"Chat not found: {chat_id}",
        )

    # pylint: disable=protected-access
    session_path = session._get_save_path(
        chat_spec.session_id,
        chat_spec.user_id,
    )

    state = {}
    try:
        with open(session_path, "r", encoding="utf-8") as file:
            state = json.load(file)
    except Exception:
        state = {}

    memories = state.get("agent", {}).get("memory", [])
    messages = []
    if memories:
        memory = InMemoryMemory()
        memory.load_state_dict(memories)
        memories = await memory.get_memory()
        messages = agentscope_msg_to_message(memories)

    pending_plan = None
    if isinstance(chat_spec.meta, dict) and chat_spec.meta.get("pending_plan"):
        try:
            pending_plan = PendingPlan.model_validate(
                chat_spec.meta["pending_plan"],
            )
        except Exception:
            pending_plan = None

    if isinstance(chat_spec.meta, dict):
        serialized_plan_history = chat_spec.meta.get("plan_history_messages")
        if isinstance(serialized_plan_history, list):
            for item in serialized_plan_history:
                try:
                    messages.append(Message.model_validate(item))
                except Exception:
                    continue

    if pending_plan is not None:
        messages.extend(build_history_messages_for_pending_plan(pending_plan))

    messages = _dedupe_messages_keep_last(messages)
    messages = _apply_latest_plan_approval_status(messages)
    return ChatHistory(messages=messages)


@router.put("/{chat_id}", response_model=ChatSpec)
async def update_chat(
    chat_id: str,
    spec: ChatSpec,
    mgr: ChatManager = Depends(get_chat_manager),
):
    """Update an existing chat.

    Args:
        chat_id: Chat UUID
        spec: Updated chat specification
        mgr: Chat manager dependency

    Returns:
        Updated chat spec

    Raises:
        HTTPException: If chat_id mismatch (400) or not found (404)
    """
    if spec.id != chat_id:
        raise HTTPException(
            status_code=400,
            detail="chat_id mismatch",
        )

    # Check if exists
    existing = await mgr.get_chat(chat_id)
    if not existing:
        raise HTTPException(
            status_code=404,
            detail=f"Chat not found: {chat_id}",
        )

    updated = await mgr.update_chat(spec)
    return updated


@router.patch("/{chat_id}/meta", response_model=ChatSpec)
async def patch_chat_meta(
    chat_id: str,
    request: ChatMetaPatchRequest,
    mgr: ChatManager = Depends(get_chat_manager),
):
    """Patch only the metadata of an existing chat."""
    existing = await mgr.get_chat(chat_id)
    if not existing:
        raise HTTPException(
            status_code=404,
            detail=f"Chat not found: {chat_id}",
        )

    existing.meta = {
        **(existing.meta or {}),
        **request.meta,
    }
    updated = await mgr.update_chat(existing)
    return updated


@router.delete("/{chat_id}", response_model=dict)
async def delete_chat(
    chat_id: str,
    mgr: ChatManager = Depends(get_chat_manager),
):
    """Delete a chat by UUID.

    Note: This only deletes the chat spec (UUID mapping).
    JSONSession state is NOT deleted.

    Args:
        chat_id: Chat UUID
        mgr: Chat manager dependency

    Returns:
        True if deleted, False if failed

    Raises:
        HTTPException: If chat not found (404)
    """
    deleted = await mgr.delete_chats(chat_ids=[chat_id])
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail=f"Chat not found: {chat_id}",
        )
    return {"deleted": True}
