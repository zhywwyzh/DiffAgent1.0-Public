from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ..config import load_config
from ..constant import WORKING_DIR


_ENV_OVERRIDES = {
    "data_dir": "RAG_DATA_DIR",
    "embedding_base_url": "RAG_EMBEDDING_BASE_URL",
    "embedding_api_key": "RAG_EMBEDDING_API_KEY",
    "embedding_model": "RAG_EMBEDDING_MODEL",
    "embedding_dim": "RAG_EMBEDDING_DIM",
    "embedding_batch_size": "RAG_EMBEDDING_BATCH_SIZE",
    "embedding_normalize": "RAG_EMBEDDING_NORMALIZE",
    "embed_tokenizer_path": "RAG_EMBED_TOKENIZER_PATH",
    "chunk_size": "RAG_CHUNK_SIZE",
    "chunk_overlap": "RAG_CHUNK_OVERLAP",
    "top_k_default": "RAG_TOP_K_DEFAULT",
    "top_k_max": "RAG_TOP_K_MAX",
    "search_overfetch_mult": "RAG_SEARCH_OVERFETCH_MULT",
    "per_doc_max": "RAG_PER_DOC_MAX",
    "similarity_threshold": "RAG_SIMILARITY_THRESHOLD",
    "llm_base_url": "RAG_LLM_BASE_URL",
    "llm_api_key": "RAG_LLM_API_KEY",
    "llm_model": "RAG_LLM_MODEL",
    "llm_temperature": "RAG_LLM_TEMPERATURE",
    "llm_max_tokens": "RAG_LLM_MAX_TOKENS",
    "rag_debug": "RAG_DEBUG",
    "ingest_max_workers": "RAG_INGEST_MAX_WORKERS",
    "ingest_commit_chunk_batch": "RAG_INGEST_COMMIT_CHUNK_BATCH",
    "skip_unchanged": "RAG_SKIP_UNCHANGED",
}


class RagSettings(BaseModel):
    data_dir: Path = Field(default_factory=lambda: WORKING_DIR / "rag")

    embedding_base_url: str = "http://127.0.0.1:50949/v1"
    embedding_api_key: str = "EMPTY"
    embedding_model: str = "Qwen3-Embedding-8B"
    embedding_dim: int = 4096
    embedding_batch_size: int = 32
    embedding_normalize: bool = True
    embed_tokenizer_path: Path | None = None

    chunk_size: int = 500
    chunk_overlap: int = 100

    top_k_default: int = 8
    top_k_max: int = 20
    search_overfetch_mult: int = 5
    per_doc_max: int = 3
    similarity_threshold: float = 0.35

    llm_base_url: str = "http://127.0.0.1:2232/v1"
    llm_api_key: str = "EMPTY"
    llm_model: str = "qwen3-vl-8b-instruct"
    llm_temperature: float = 0.2
    llm_max_tokens: int = 512

    rag_debug: bool = False
    ingest_max_workers: int = Field(
        default_factory=lambda: max(4, min(8, os.cpu_count() or 4))
    )
    ingest_commit_chunk_batch: int = 256
    skip_unchanged: bool = True

    @property
    def index_dir(self) -> Path:
        return self.data_dir / "index"

    @property
    def docs_dir(self) -> Path:
        return self.data_dir / "docs"

    @property
    def faiss_index_path(self) -> Path:
        return self.index_dir / "index.faiss"

    @property
    def meta_db_path(self) -> Path:
        return self.index_dir / "meta.db"


@lru_cache
def get_rag_settings() -> RagSettings:
    base = RagSettings().model_dump(mode="json")
    config = load_config()
    rag_cfg = getattr(config, "rag", None)
    if rag_cfg is not None:
        cfg_data = {
            key: value
            for key, value in rag_cfg.model_dump(mode="json").items()
            if value is not None
        }
        base.update(cfg_data)

    env_overrides: dict[str, Any] = {}
    for field, env_key in _ENV_OVERRIDES.items():
        if env_key in os.environ:
            env_overrides[field] = os.environ[env_key]
    if env_overrides:
        base.update(env_overrides)

    return RagSettings.model_validate(base)
