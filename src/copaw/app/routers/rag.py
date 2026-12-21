# -*- coding: utf-8 -*-
"""RAG API endpoints."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException

from ...rag.schemas import (
    AnswerRequest,
    AnswerResponse,
    IngestRequest,
    IngestResponse,
    RetrieveRequest,
    RetrieveResponse,
    StatsResponse,
)
from ...rag.service import get_rag_service


router = APIRouter(prefix="/rag", tags=["rag"])


def _handle_error(exc: Exception) -> None:
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/ingest", response_model=IngestResponse)
async def ingest_doc(request: IngestRequest) -> IngestResponse:
    service = get_rag_service()
    try:
        return await asyncio.to_thread(
            service.ingest,
            request.source_path,
            request.doc_id,
            request.chunk_size,
            request.chunk_overlap,
        )
    except Exception as exc:
        _handle_error(exc)


@router.post("/retrieve", response_model=RetrieveResponse)
async def retrieve(request: RetrieveRequest) -> RetrieveResponse:
    service = get_rag_service()
    try:
        return await asyncio.to_thread(
            service.retrieve,
            request.query,
            request.top_k,
            request.filters,
        )
    except Exception as exc:
        _handle_error(exc)


@router.post("/answer", response_model=AnswerResponse)
async def answer(request: AnswerRequest) -> AnswerResponse:
    service = get_rag_service()
    try:
        payload: dict[str, Any] = await asyncio.to_thread(
            service.answer,
            request.query,
            request.top_k,
            request.filters,
            request.system_prompt,
            request.llm_model,
            request.max_tokens,
        )
        return AnswerResponse.model_validate(payload)
    except Exception as exc:
        _handle_error(exc)


@router.post("/rebuild", response_model=StatsResponse)
async def rebuild_index() -> StatsResponse:
    service = get_rag_service()
    try:
        return await asyncio.to_thread(service.rebuild)
    except Exception as exc:
        _handle_error(exc)


@router.get("/stats", response_model=StatsResponse)
async def stats() -> StatsResponse:
    service = get_rag_service()
    try:
        return await asyncio.to_thread(service.stats)
    except Exception as exc:
        _handle_error(exc)
