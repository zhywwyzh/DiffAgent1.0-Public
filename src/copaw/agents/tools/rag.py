# -*- coding: utf-8 -*-
"""RAG tool wrappers for CoPaw agents."""
from __future__ import annotations

import logging
from typing import Any

from agentscope.message import TextBlock
from agentscope.tool import ToolResponse

logger = logging.getLogger(__name__)


def _error_response(message: str) -> ToolResponse:
    return ToolResponse(content=[TextBlock(type="text", text=message)])


def _format_snippet(text: str, limit: int = 500) -> str:
    if text is None:
        return ""
    snippet = str(text).strip()
    if len(snippet) > limit:
        return snippet[:limit] + "..."
    return snippet


def _format_retrieval(results: list[dict[str, Any]]) -> str:
    if not results:
        return "No retrieval results."
    lines = ["Retrieved snippets:"]
    for idx, item in enumerate(results, start=1):
        lines.append(
            "[{idx}] score={score:.4f} doc_id={doc_id} source={source} lines={ls}-{le}".format(
                idx=idx,
                score=float(item.get("score", 0.0)),
                doc_id=item.get("doc_id", ""),
                source=item.get("source_path", ""),
                ls=item.get("line_start", ""),
                le=item.get("line_end", ""),
            ),
        )
        lines.append(_format_snippet(item.get("text", "")))
    return "\n".join(lines)


def _format_citations(citations: list[dict[str, Any]]) -> str:
    if not citations:
        return "No citations."
    lines = ["Citations:"]
    for idx, item in enumerate(citations, start=1):
        lines.append(
            "[C{idx}] score={score:.4f} doc_id={doc_id} source={source} lines={ls}-{le}".format(
                idx=idx,
                score=float(item.get("score", 0.0)),
                doc_id=item.get("doc_id", ""),
                source=item.get("source_path", ""),
                ls=item.get("line_start", ""),
                le=item.get("line_end", ""),
            ),
        )
    return "\n".join(lines)


async def rag_retrieve(
    query: str,
    top_k: int = 5,
    filters: dict[str, object] | None = None,
) -> ToolResponse:
    """
    Retrieve relevant snippets from the RAG index.

    Args:
        query: Query text.
        top_k: Number of results to return.
        filters: Optional filters (doc_id/source_path).
    """
    if not query:
        return _error_response("Error: query is empty.")

    try:
        from copaw.rag.service import get_rag_service

        service = get_rag_service()
        resp = service.retrieve(query=query, top_k=top_k, filters=filters)
        payload = resp.model_dump(mode="json")
        text = _format_retrieval(payload.get("results", []))
        return ToolResponse(content=[TextBlock(type="text", text=text)])
    except Exception as exc:
        logger.warning("rag_retrieve failed: %s", exc)
        return _error_response(f"RAG retrieve failed: {exc}")


async def rag_answer(
    query: str,
    top_k: int = 5,
    filters: dict[str, object] | None = None,
    system_prompt: str | None = None,
    llm_model: str | None = None,
    max_tokens: int | None = None,
    include_context: bool = False,
) -> ToolResponse:
    """
    Answer a query using RAG (retrieve + generate).

    Args:
        query: Query text.
        top_k: Number of retrieved chunks.
        filters: Optional filters (doc_id/source_path).
        system_prompt: Optional system prompt override.
        llm_model: Optional LLM model override.
        max_tokens: Optional max tokens override.
        include_context: Include retrieved context in output if available.
    """
    if not query:
        return _error_response("Error: query is empty.")

    try:
        from copaw.rag.service import get_rag_service

        service = get_rag_service()
        payload = service.answer(
            query=query,
            top_k=top_k,
            filters=filters,
            system_prompt=system_prompt,
            llm_model=llm_model,
            max_tokens=max_tokens,
        )
        answer = payload.get("answer", "")
        citations = payload.get("citations", [])
        context = payload.get("used_context")

        parts = ["Answer:", answer or "(empty)", "", _format_citations(citations)]
        if include_context and context:
            parts.extend(["", "Context:", _format_snippet(str(context), limit=2000)])

        return ToolResponse(content=[TextBlock(type="text", text="\n".join(parts))])
    except Exception as exc:
        logger.warning("rag_answer failed: %s", exc)
        return _error_response(f"RAG answer failed: {exc}")
