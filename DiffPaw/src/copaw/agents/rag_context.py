# -*- coding: utf-8 -*-
"""Helpers for building temporary RAG context for the current turn."""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def tool_response_to_text(resp: Any) -> str:
    """Best-effort conversion of ToolResponse-like objects to plain text."""
    if resp is None:
        return ""

    if isinstance(resp, str):
        return resp.strip()

    content = getattr(resp, "content", None)

    if isinstance(content, str):
        return content.strip()

    parts: list[str] = []

    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str) and text.strip():
                    parts.append(text.strip())
                continue

            text = getattr(block, "text", None)
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())

    if parts:
        return "\n\n".join(parts).strip()

    return str(resp).strip()


async def build_memory_rag_context(
    memory_manager: Any,
    query: str,
    *,
    max_results: int = 5,
    min_score: float = 0.1,
    max_chars: int = 4000,
) -> str | None:
    """Run memory search and return compact text for temporary prompting."""
    if memory_manager is None:
        return None

    query = (query or "").strip()
    if not query:
        return None

    try:
        result = await memory_manager.memory_search(
            query=query,
            max_results=max_results,
            min_score=min_score,
        )
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("Auto-RAG retrieval failed: %s", exc, exc_info=True)
        return None

    text = tool_response_to_text(result)
    if not text:
        return None

    if text.lower().startswith("error:"):
        return None

    if len(text) > max_chars:
        text = text[: max_chars - 32].rstrip() + "\n\n[...]"

    return text