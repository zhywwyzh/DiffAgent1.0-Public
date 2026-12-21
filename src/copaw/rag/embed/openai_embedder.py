from __future__ import annotations

import re
import os
from dataclasses import dataclass
import logging
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np

try:  # pragma: no cover - optional dependency
    from openai import OpenAI
except ImportError as exc:  # pragma: no cover - optional dependency
    OpenAI = None
    _OPENAI_IMPORT_ERROR = exc

logger = logging.getLogger(__name__)


# =========================================================
# Model Spec
# =========================================================

@dataclass(frozen=True)
class _ModelSpec:
    name: str
    query_prefix: str = ""
    doc_prefix: str = ""
    qwen_instruct: bool = False
    supports_dimensions: bool = False


def _infer_spec(model: str) -> _ModelSpec:
    m = (model or "").lower()

    if "qwen3-embedding" in m:
        return _ModelSpec(
            name="qwen3",
            qwen_instruct=True,
            supports_dimensions=True,
        )

    if "e5" in m:
        return _ModelSpec(
            name="e5",
            query_prefix="query: ",
            doc_prefix="passage: ",
        )

    if "nomic-embed-text" in m:
        return _ModelSpec(
            name="nomic",
            query_prefix="search_query: ",
            doc_prefix="search_document: ",
        )

    return _ModelSpec(name="generic")


# =========================================================
# Embedder
# =========================================================

class OpenAIEmbedder:

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        dim: int,
        batch_size: int = 16,
        normalize: bool = True,
        qwen_task: Optional[str] = None,
        tokenizer_path: Optional[str | Path] = None,
    ) -> None:

        self.base_url = base_url
        if OpenAI is None:  # pragma: no cover - optional dependency
            raise RuntimeError(
                "openai is required for RAG embeddings. Install with "
                "`pip install 'copaw[rag]'`.",
            ) from _OPENAI_IMPORT_ERROR
        self.client = OpenAI(base_url=base_url, api_key=api_key)
        self.model = model
        self.dim = int(dim)
        self.batch_size = int(batch_size)
        self.normalize = bool(normalize)

        self.spec = _infer_spec(model)

        default_qwen_task = (
            "Given a web search query, retrieve relevant passages that answer the query"
        )
        self.qwen_task = (
            qwen_task
            or os.getenv("RAG_EMBED_QWEN_INSTRUCT", "").strip()
            or default_qwen_task
        )

        # Optional tokenizer (mainly for E5 token-based shrinking)
        if "e5" in self.model.lower():
            resolved = (
                tokenizer_path
                or os.getenv("RAG_EMBED_TOKENIZER_PATH", "").strip()
                or os.getenv("RAG_E5_TOKENIZER_PATH", "").strip()
            )
            if resolved:
                try:
                    from transformers import AutoTokenizer

                    self._hf_tokenizer = AutoTokenizer.from_pretrained(
                        str(resolved),
                        local_files_only=True,
                    )
                    logger.info("Loaded E5 tokenizer from %s", resolved)
                except Exception as exc:
                    logger.warning(
                        "Failed to load tokenizer from %s: %s",
                        resolved,
                        exc,
                    )
                    self._hf_tokenizer = None
            else:
                self._hf_tokenizer = None
        else:
            self._hf_tokenizer = None

    # =========================================================
    # Public APIs
    # =========================================================

    def embed_documents(self, texts: List[str]) -> np.ndarray:
        return self.embed_texts(texts, purpose="document")

    def embed_queries(self, texts: List[str]) -> np.ndarray:
        return self.embed_texts(texts, purpose="query")

    def embed_texts(
        self,
        texts: List[str],
        purpose: Optional[str] = None,
        role: Optional[str] = None,
    ) -> np.ndarray:

        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)

        # 🔥 兼容旧 role
        if purpose is None and role is not None:
            purpose = role

        if purpose is None:
            purpose = "document"

        formatted = [
            self._format_input(t, is_query=(purpose == "query"))
            for t in texts
        ]

        chunks: List[np.ndarray] = []
        for start in range(0, len(formatted), self.batch_size):
            batch = formatted[start: start + self.batch_size]
            vectors = self._embed_batch(batch)
            chunks.append(vectors)

        embeddings = np.vstack(chunks)

        if self.normalize and embeddings.size:
            norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
            embeddings = embeddings / np.clip(norms, 1e-12, None)

        return embeddings

    # =========================================================
    # Formatting
    # =========================================================

    def _format_input(self, text: str, is_query: bool) -> str:
        raw = "" if text is None else str(text)

        if self.spec.qwen_instruct and is_query:
            return f"Instruct: {self.qwen_task}\nQuery: {raw}"

        prefix = self.spec.query_prefix if is_query else self.spec.doc_prefix
        if prefix:
            return f"{prefix}{raw}"

        return raw

    # =========================================================
    # Context error handling
    # =========================================================

    def _is_ctx_len_error(self, msg: str) -> bool:
        if not msg:
            return False
        m = msg.lower()
        return "maximum context length" in m

    def _parse_ctx_error(self, msg: str) -> Optional[Tuple[int, int]]:
        m = re.search(
            r"maximum context length is (\d+)\s+tokens.*request has (\d+)\s+input tokens",
            msg,
        )
        if not m:
            return None
        return int(m.group(1)), int(m.group(2))

    def _token_shrink(self, text: str, msg: str) -> str:

        parsed = self._parse_ctx_error(msg)

        if parsed:
            max_tokens, _ = parsed
            max_tokens = max_tokens - 5
        else:
            max_tokens = 500

        if self._hf_tokenizer is None:
            return text[: int(len(text) * 0.6)]

        encoded = self._hf_tokenizer(
            text,
            truncation=True,
            max_length=max_tokens,
            return_tensors=None,
        )

        return self._hf_tokenizer.decode(
            encoded["input_ids"],
            skip_special_tokens=True,
        )

    # =========================================================
    # Core embedding
    # =========================================================

    def _embed_batch(self, batch: List[str]) -> np.ndarray:

        if not batch:
            return np.zeros((0, self.dim), dtype=np.float32)

        def _call(inputs: List[str]) -> np.ndarray:
            response = self.client.embeddings.create(
                model=self.model,
                input=inputs,
                encoding_format="float",
            )

            items = sorted(response.data, key=lambda item: item.index)
            vectors = np.array(
                [item.embedding for item in items],
                dtype=np.float32,
            )

            if vectors.shape[0] != len(inputs):
                raise RuntimeError("Embedding response size mismatch.")

            return vectors

        try:
            return _call(batch)

        except Exception as exc:
            msg = str(exc)

            if not self._is_ctx_len_error(msg):
                raise RuntimeError(
                    f"Embedding request failed (model={self.model}): {exc}"
                ) from exc

            # 🔥 先拆 batch
            if len(batch) > 1:
                mid = len(batch) // 2
                left = self._embed_batch(batch[:mid])
                right = self._embed_batch(batch[mid:])
                return np.vstack([left, right])

            # 🔥 单条 token 级 shrink
            text = batch[0]
            for _ in range(5):
                text = self._token_shrink(text, msg)
                try:
                    return _call([text])
                except Exception as exc2:
                    msg = str(exc2)
                    if not self._is_ctx_len_error(msg):
                        raise

            raise RuntimeError(
                f"Embedding failed after tokenizer shrinking (model={self.model})"
            )
