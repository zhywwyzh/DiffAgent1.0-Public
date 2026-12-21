from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Callable, Dict, Optional

from copaw.rag.config import RagSettings, get_rag_settings
from copaw.rag.embed.openai_embedder import OpenAIEmbedder
from copaw.rag.generate.answerer import Answerer
from copaw.rag.generate.llm_client import OpenAIChatClient
from copaw.rag.ingest.chunker import chunk_text
from copaw.rag.ingest.loader import load_text
from copaw.rag.index.faiss_index import FaissIndex
from copaw.rag.index.metadata import MetadataStore
from copaw.rag.retrieval.retriever import Retriever
from copaw.rag.schemas import IngestResponse, RetrieveResponse, StatsResponse

logger = logging.getLogger("rag")


@dataclass
class PreparedDoc:
    source_path: str
    doc_id: str
    chunks: list[dict]
    file_size: int | None = None
    file_mtime_ns: int | None = None


class RAGService:
    def __init__(self, settings: RagSettings) -> None:
        self.settings = settings
        self.lock = Lock()
        self._init_paths()
        self.embedder = OpenAIEmbedder(
            base_url=settings.embedding_base_url,
            api_key=settings.embedding_api_key,
            model=settings.embedding_model,
            dim=settings.embedding_dim,
            batch_size=settings.embedding_batch_size,
            normalize=settings.embedding_normalize,
            tokenizer_path=settings.embed_tokenizer_path,
        )
        self.metadata = MetadataStore(settings.meta_db_path)
        self.index = FaissIndex(settings.embedding_dim, settings.faiss_index_path)
        self.retriever = Retriever(settings, self.embedder, self.index, self.metadata)
        self.llm_client = OpenAIChatClient(settings.llm_base_url, settings.llm_api_key)
        self.answerer = Answerer(settings, self.retriever, self.llm_client)

    def _init_paths(self) -> None:
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings.index_dir.mkdir(parents=True, exist_ok=True)
        self.settings.docs_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _build_doc_id(source_path: str, root_dir: Path) -> str:
        try:
            rel_path = Path(source_path).resolve().relative_to(root_dir)
            return rel_path.as_posix()
        except ValueError:
            rel_path = os.path.relpath(source_path, root_dir)
            return Path(rel_path).as_posix()

    @staticmethod
    def _stat_source(source_path: str) -> tuple[int, int]:
        stat = Path(source_path).stat()
        mtime_ns = getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000))
        return int(stat.st_size), int(mtime_ns)

    def _get_doc_state(self, source_path: str) -> Optional[Dict[str, object]]:
        resolved_path = str(Path(source_path).expanduser().resolve())
        return self.metadata.get_doc_state_by_source(resolved_path)

    def _is_unchanged(self, source_path: str) -> tuple[bool, Optional[Dict[str, object]]]:
        resolved_path = str(Path(source_path).expanduser().resolve())
        state = self.metadata.get_doc_state_by_source(resolved_path)
        if not state:
            return False, None
        file_size, file_mtime_ns = self._stat_source(resolved_path)
        return (
            state.get("file_size") == file_size
            and state.get("file_mtime_ns") == file_mtime_ns,
            state,
        )

    # =========================================================
    # Prepare phase (can run concurrently)
    # =========================================================

    def _prepare_doc(
        self,
        source_path: str,
        doc_id: Optional[str] = None,
        chunk_size: Optional[int] = None,
        chunk_overlap: Optional[int] = None,
    ) -> PreparedDoc:
        resolved_path = str(Path(source_path).expanduser().resolve())
        root_dir = self.settings.data_dir.parent
        desired_doc_id = doc_id or self._build_doc_id(resolved_path, root_dir)

        file_size, file_mtime_ns = self._stat_source(resolved_path)
        text = load_text(resolved_path)
        size = chunk_size or self.settings.chunk_size
        overlap = chunk_overlap or self.settings.chunk_overlap
        chunks = chunk_text(text, size, overlap, Path(resolved_path).suffix.lower())

        if not chunks:
            raise ValueError(f"No valid chunks generated: {resolved_path}")

        return PreparedDoc(
            source_path=resolved_path,
            doc_id=desired_doc_id,
            chunks=chunks,
            file_size=file_size,
            file_mtime_ns=file_mtime_ns,
        )

    # =========================================================
    # Commit phase (single writer)
    # =========================================================

    def _commit_prepared_docs(
        self,
        docs: list[PreparedDoc],
        *,
        persist: bool = True,
    ) -> list[IngestResponse]:
        if not docs:
            return []

        all_texts: list[str] = []
        chunk_counts: list[int] = []

        for doc in docs:
            texts = [chunk["text"] for chunk in doc.chunks]
            all_texts.extend(texts)
            chunk_counts.append(len(texts))

        embeddings = self.embedder.embed_texts(
            all_texts,
            role="document",
        )

        if embeddings.shape[0] != len(all_texts):
            raise RuntimeError("Embedding size mismatch")
        if embeddings.shape[1] != self.settings.embedding_dim:
            raise RuntimeError("Embedding dimension mismatch")

        responses: list[IngestResponse] = []

        with self.lock, self.metadata.transaction() as conn:
            cursor = 0

            for doc, n_chunks in zip(docs, chunk_counts):
                doc_vectors = embeddings[cursor : cursor + n_chunks]
                cursor += n_chunks

                existing_doc_id = self.metadata.get_doc_id_by_source(doc.source_path, conn=conn)
                if existing_doc_id:
                    removed_ids = self.metadata.delete_chunks_by_doc(
                        existing_doc_id,
                        conn=conn,
                        commit=False,
                    )
                    self.index.remove(removed_ids)

                self.metadata.upsert_doc(
                    doc.doc_id,
                    doc.source_path,
                    file_size=doc.file_size,
                    file_mtime_ns=doc.file_mtime_ns,
                    conn=conn,
                    commit=False,
                )
                ids = self.metadata.insert_chunks(
                    doc.doc_id,
                    doc.chunks,
                    conn=conn,
                    commit=False,
                )

                if len(ids) != n_chunks:
                    conn.rollback()
                    raise RuntimeError("Chunk id count mismatch")

                conn.commit()

                try:
                    self.index.add(doc_vectors, ids)
                except Exception:
                    self.metadata.delete_chunks_by_ids(ids, conn=conn, commit=True)
                    raise

                responses.append(
                    IngestResponse(
                        doc_id=doc.doc_id,
                        source_path=doc.source_path,
                        chunks_added=n_chunks,
                    )
                )

            if persist:
                self.index.persist()

        for resp in responses:
            logger.info(
                "RAG ingest doc=%s source=%s chunks=%d",
                resp.doc_id,
                resp.source_path,
                resp.chunks_added,
            )

        return responses

    # =========================================================
    # Public ingest APIs
    # =========================================================

    def ingest(
        self,
        source_path: str,
        doc_id: Optional[str] = None,
        chunk_size: Optional[int] = None,
        chunk_overlap: Optional[int] = None,
        skip_unchanged: Optional[bool] = None,
    ) -> IngestResponse:
        resolved_path = str(Path(source_path).expanduser().resolve())
        used_skip = self.settings.skip_unchanged if skip_unchanged is None else skip_unchanged
        if used_skip and doc_id is None:
            unchanged, state = self._is_unchanged(resolved_path)
            if unchanged and state is not None:
                existing_doc_id = str(state.get("doc_id"))
                logger.info("RAG ingest skip unchanged source=%s", resolved_path)
                return IngestResponse(
                    doc_id=existing_doc_id,
                    source_path=resolved_path,
                    chunks_added=0,
                )

        prepared = self._prepare_doc(
            source_path=resolved_path,
            doc_id=doc_id,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
        return self._commit_prepared_docs([prepared], persist=True)[0]

    def ingest_many(
        self,
        source_paths: list[str],
        *,
        max_workers: Optional[int] = None,
        commit_chunk_batch: Optional[int] = None,
        chunk_size: Optional[int] = None,
        chunk_overlap: Optional[int] = None,
        continue_on_error: bool = False,
        skip_unchanged: Optional[bool] = None,
        persist_at_end: bool = True,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        error_callback: Optional[Callable[[str, Exception], None]] = None,
    ) -> list[IngestResponse]:
        if not source_paths:
            return []

        used_skip = self.settings.skip_unchanged if skip_unchanged is None else skip_unchanged
        used_workers = max_workers or getattr(self.settings, "ingest_max_workers", 4)
        used_workers = max(1, int(used_workers))

        if commit_chunk_batch is None:
            configured_commit_batch = getattr(self.settings, "ingest_commit_chunk_batch", 0) or 0
            if configured_commit_batch > 0:
                commit_chunk_batch = int(configured_commit_batch)
            else:
                commit_chunk_batch = max(self.settings.embedding_batch_size * 8, self.settings.embedding_batch_size)
        commit_chunk_batch = max(int(commit_chunk_batch), int(self.settings.embedding_batch_size))

        uniq_paths: list[str] = []
        seen: set[str] = set()
        for path in source_paths:
            resolved = str(Path(path).expanduser().resolve())
            if resolved not in seen:
                seen.add(resolved)
                uniq_paths.append(resolved)

        total_files = len(uniq_paths)
        skipped_responses: list[IngestResponse] = []
        work_paths: list[str] = []

        for path in uniq_paths:
            if used_skip:
                unchanged, state = self._is_unchanged(path)
                if unchanged and state is not None:
                    skipped_responses.append(
                        IngestResponse(
                            doc_id=str(state.get("doc_id")),
                            source_path=path,
                            chunks_added=0,
                        )
                    )
                    continue
            work_paths.append(path)

        logger.info(
            "RAG ingest_many start total=%d work=%d skipped=%d workers=%d embed_batch=%d commit_chunk_batch=%d",
            total_files,
            len(work_paths),
            len(skipped_responses),
            used_workers,
            self.settings.embedding_batch_size,
            commit_chunk_batch,
        )

        responses: list[IngestResponse] = []
        pending_docs: list[PreparedDoc] = []
        pending_chunks = 0
        committed_files = len(skipped_responses)

        for resp in skipped_responses:
            if progress_callback is not None:
                progress_callback(committed_files - len(skipped_responses) + skipped_responses.index(resp) + 1, total_files, resp.source_path)

        def flush_pending() -> None:
            nonlocal pending_docs, pending_chunks, responses, committed_files

            if not pending_docs:
                return

            batch_responses = self._commit_prepared_docs(
                pending_docs,
                persist=False,
            )
            responses.extend(batch_responses)

            for resp in batch_responses:
                committed_files += 1
                if progress_callback is not None:
                    progress_callback(committed_files, total_files, resp.source_path)

            logger.info(
                "RAG ingest_many committed docs=%d batch_chunks=%d total_done=%d/%d",
                len(batch_responses),
                sum(r.chunks_added for r in batch_responses),
                committed_files,
                total_files,
            )

            pending_docs = []
            pending_chunks = 0

        with ThreadPoolExecutor(max_workers=used_workers, thread_name_prefix="rag-prepare") as pool:
            futures = {
                pool.submit(
                    self._prepare_doc,
                    path,
                    None,
                    chunk_size,
                    chunk_overlap,
                ): path
                for path in work_paths
            }

            for future in as_completed(futures):
                source_path = futures[future]

                try:
                    prepared = future.result()
                except Exception as exc:
                    logger.exception("RAG prepare failed source=%s", source_path)
                    if error_callback is not None:
                        error_callback(source_path, exc)
                    if continue_on_error:
                        committed_files += 1
                        if progress_callback is not None:
                            progress_callback(committed_files, total_files, source_path)
                        continue
                    raise

                pending_docs.append(prepared)
                pending_chunks += len(prepared.chunks)

                if pending_chunks >= commit_chunk_batch:
                    flush_pending()

        if pending_docs:
            flush_pending()

        if persist_at_end and responses:
            with self.lock:
                self.index.persist()

        logger.info(
            "RAG ingest_many finished total=%d success=%d skipped=%d",
            total_files,
            len(responses),
            len(skipped_responses),
        )

        ordered: dict[str, IngestResponse] = {
            resp.source_path: resp for resp in skipped_responses + responses
        }
        return [ordered[path] for path in uniq_paths if path in ordered]

    def rebuild(self) -> StatsResponse:
        """
        Rebuild FAISS index from stored chunks in meta.db.
        IMPORTANT: if prefix/instruction policy changes, call rebuild() (or re-ingest)
        so document embeddings are recomputed consistently.
        """
        with self.lock:
            if self.settings.faiss_index_path.exists():
                self.settings.faiss_index_path.unlink()
            self.index = FaissIndex(self.settings.embedding_dim, self.settings.faiss_index_path)
            self.retriever = Retriever(self.settings, self.embedder, self.index, self.metadata)
            self.answerer = Answerer(self.settings, self.retriever, self.llm_client)

            all_chunks = self.metadata.iter_all_chunks()
            ids: list[int] = []
            texts: list[str] = []

            for chunk in all_chunks:
                ids.append(int(chunk["id"]))
                texts.append(str(chunk["text"]))
                if len(texts) >= self.settings.embedding_batch_size:
                    vectors = self.embedder.embed_texts(texts, role="document")
                    if vectors.shape[1] != self.settings.embedding_dim:
                        raise RuntimeError("Embedding dimension mismatch")
                    self.index.add(vectors, ids)
                    ids = []
                    texts = []

            if texts:
                vectors = self.embedder.embed_texts(texts, role="document")
                if vectors.shape[1] != self.settings.embedding_dim:
                    raise RuntimeError("Embedding dimension mismatch")
                self.index.add(vectors, ids)

            self.index.persist()

        stats = self.metadata.stats()
        return StatsResponse(
            documents=stats["documents"],
            chunks=stats["chunks"],
            index_size=self.index.size,
        )

    def retrieve(
        self,
        query: str,
        top_k: Optional[int] = None,
        filters: Optional[Dict[str, object]] = None,
    ) -> RetrieveResponse:
        used_top_k = top_k or self.settings.top_k_default
        used_top_k = min(used_top_k, self.settings.top_k_max)
        with self.lock:
            results = self.retriever.retrieve(query, used_top_k, filters)
        hit_summary = [(item["doc_id"], item["chunk_id"], item["score"]) for item in results]
        logger.info(
            "RAG retrieve query='%s' top_k=%s hits=%d details=%s",
            query,
            used_top_k,
            len(results),
            hit_summary,
        )
        return RetrieveResponse(query=query, top_k=used_top_k, results=results)

    def answer(
        self,
        query: str,
        top_k: Optional[int] = None,
        filters: Optional[Dict[str, object]] = None,
        system_prompt: Optional[str] = None,
        llm_model: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ) -> Dict[str, object]:
        used_top_k = top_k or self.settings.top_k_default
        used_top_k = min(used_top_k, self.settings.top_k_max)
        with self.lock:
            retrieval_results = self.retriever.retrieve(query, used_top_k, filters)
        top_score = retrieval_results[0]["score"] if retrieval_results else None
        hit_summary = [
            (item["doc_id"], item["chunk_id"], item["score"]) for item in retrieval_results
        ]
        logger.info(
            "RAG retrieve query='%s' top_k=%s hits=%d top_score=%s",
            query,
            used_top_k,
            len(retrieval_results),
            top_score,
        )
        logger.info("RAG retrieve hits=%s", hit_summary)

        payload = self.answerer.answer(
            query=query,
            top_k=used_top_k,
            filters=filters,
            system_prompt=system_prompt,
            llm_model=llm_model,
            max_tokens=max_tokens,
            retrieval_results=retrieval_results,
        )

        if payload.get("llm_latency") is not None:
            logger.info("RAG LLM latency %.2fs", payload["llm_latency"])
        payload.pop("llm_latency", None)

        if not self.settings.rag_debug:
            payload["used_context"] = None

        return payload

    def stats(self) -> StatsResponse:
        meta = self.metadata.stats()
        return StatsResponse(
            documents=meta["documents"],
            chunks=meta["chunks"],
            index_size=self.index.size,
        )


_rag_service: Optional[RAGService] = None
_rag_lock = Lock()


def get_rag_service() -> RAGService:
    global _rag_service
    if _rag_service is None:
        with _rag_lock:
            if _rag_service is None:
                settings = get_rag_settings()
                _rag_service = RAGService(settings)
    return _rag_service
