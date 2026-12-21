from __future__ import annotations

from typing import Dict, List, Optional, Union

from pydantic import BaseModel, Field


class IngestRequest(BaseModel):
    source_path: str = Field(..., description="Local file path to ingest")
    doc_id: Optional[str] = Field(None, description="Optional document id override")
    chunk_size: Optional[int] = Field(None, description="Override chunk size")
    chunk_overlap: Optional[int] = Field(None, description="Override chunk overlap")


class IngestResponse(BaseModel):
    doc_id: str
    source_path: str
    chunks_added: int


class RetrieveRequest(BaseModel):
    query: str
    top_k: Optional[int] = None
    filters: Optional[Dict[str, Union[str, List[str]]]] = None


class RetrieveChunk(BaseModel):
    doc_id: str
    chunk_id: Union[int, str]
    score: float
    text: str
    source_path: str
    line_start: Optional[int] = None
    line_end: Optional[int] = None


class RetrieveResponse(BaseModel):
    query: str
    top_k: int
    results: List[RetrieveChunk]


class AnswerRequest(BaseModel):
    query: str
    top_k: Optional[int] = None
    llm_model: Optional[str] = None
    system_prompt: Optional[str] = None
    max_tokens: Optional[int] = None
    filters: Optional[Dict[str, Union[str, List[str]]]] = None


class Citation(BaseModel):
    doc_id: str
    chunk_id: Union[int, str]
    source_path: str
    score: float
    line_start: Optional[int] = None
    line_end: Optional[int] = None


class AnswerResponse(BaseModel):
    answer: str
    citations: List[Citation]
    retrieval_query: str
    used_context: Optional[str] = None


class StatsResponse(BaseModel):
    documents: int
    chunks: int
    index_size: int
