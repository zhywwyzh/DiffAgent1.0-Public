from __future__ import annotations

from typing import Dict, List, Optional

from copaw.rag.config import RagSettings
from copaw.rag.embed.openai_embedder import OpenAIEmbedder
from copaw.rag.index.faiss_index import FaissIndex
from copaw.rag.index.metadata import MetadataStore


class Retriever:
    def __init__(
        self,
        settings: RagSettings,
        embedder: OpenAIEmbedder,
        index: FaissIndex,
        metadata: MetadataStore,
    ) -> None:
        self.settings = settings
        self.embedder = embedder
        self.index = index
        self.metadata = metadata

    def _normalize_filters(self, filters: Optional[Dict[str, object]]) -> Dict[str, List[str]]:
        normalized: Dict[str, List[str]] = {}
        if not filters:
            return normalized
        for key in ("doc_id", "source_path"):
            if key in filters and filters[key] is not None:
                value = filters[key]
                if isinstance(value, list):
                    normalized[key] = [str(item) for item in value]
                else:
                    normalized[key] = [str(value)]
        return normalized

    def retrieve(
        self, query: str, top_k: Optional[int] = None, filters: Optional[Dict[str, object]] = None
    ) -> List[Dict[str, object]]:
        if not query:
            return []
        if self.index.size == 0:
            return []

        request_top_k = top_k or self.settings.top_k_default
        request_top_k = min(request_top_k, self.settings.top_k_max)
        search_k = min(
            request_top_k * self.settings.search_overfetch_mult,
            max(self.index.size, request_top_k),
        )

        # ✅ query 侧必须 role="query"
        query_vec = self.embedder.embed_texts([query], role="query")
        scores, ids = self.index.search(query_vec, search_k)
        ids_list = ids[0].tolist()
        scores_list = scores[0].tolist()

        filters_norm = self._normalize_filters(filters)
        allowed_doc_ids = set(filters_norm.get("doc_id", [])) if filters_norm else None
        allowed_source_paths = (
            set(filters_norm.get("source_path", [])) if filters_norm else None
        )

        meta_map = self.metadata.fetch_chunks_by_ids(
            [item for item in ids_list if item != -1]
        )

        results: List[Dict[str, object]] = []
        per_doc_counts: Dict[str, int] = {}

        for vec_id, score in zip(ids_list, scores_list):
            if vec_id == -1:
                continue
            meta = meta_map.get(vec_id)
            if not meta:
                continue
            doc_id = meta["doc_id"]
            source_path = meta["source_path"]
            if allowed_doc_ids is not None and doc_id not in allowed_doc_ids:
                continue
            if allowed_source_paths is not None and source_path not in allowed_source_paths:
                continue

            current_count = per_doc_counts.get(doc_id, 0)
            if current_count >= self.settings.per_doc_max:
                continue

            per_doc_counts[doc_id] = current_count + 1
            chunk_ref = f"{doc_id}#{meta['chunk_id']}"
            results.append(
                {
                    "doc_id": doc_id,
                    "chunk_id": chunk_ref,
                    "score": float(score),
                    "text": meta["text"],
                    "source_path": source_path,
                    "line_start": meta.get("line_start"),
                    "line_end": meta.get("line_end"),
                }
            )
            if len(results) >= request_top_k:
                break

        return results