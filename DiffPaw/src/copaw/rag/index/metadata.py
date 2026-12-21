from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional


class MetadataStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        conn = self._connect()
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                doc_id TEXT PRIMARY KEY,
                source_path TEXT UNIQUE NOT NULL,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                file_size INTEGER,
                file_mtime_ns INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                doc_id TEXT NOT NULL,
                chunk_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                line_start INTEGER,
                line_end INTEGER,
                created_at INTEGER NOT NULL,
                FOREIGN KEY(doc_id) REFERENCES documents(doc_id)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_source ON documents(source_path)"
        )
        self._ensure_document_columns(conn)
        conn.commit()
        conn.close()

    def _ensure_document_columns(self, conn: sqlite3.Connection) -> None:
        rows = conn.execute("PRAGMA table_info(documents)").fetchall()
        columns = {row["name"] for row in rows}
        if "file_size" not in columns:
            conn.execute("ALTER TABLE documents ADD COLUMN file_size INTEGER")
        if "file_mtime_ns" not in columns:
            conn.execute("ALTER TABLE documents ADD COLUMN file_mtime_ns INTEGER")

    def get_doc_state_by_source(
        self,
        source_path: str,
        conn: sqlite3.Connection | None = None,
    ) -> Optional[Dict[str, object]]:
        owns_conn = conn is None
        conn = conn or self._connect()
        try:
            row = conn.execute(
                """
                SELECT doc_id, source_path, file_size, file_mtime_ns
                FROM documents
                WHERE source_path = ?
                """,
                (source_path,),
            ).fetchone()
            if not row:
                return None
            return {
                "doc_id": row["doc_id"],
                "source_path": row["source_path"],
                "file_size": row["file_size"],
                "file_mtime_ns": row["file_mtime_ns"],
            }
        finally:
            if owns_conn:
                conn.close()

    def get_doc_id_by_source(
        self,
        source_path: str,
        conn: sqlite3.Connection | None = None,
    ) -> Optional[str]:
        state = self.get_doc_state_by_source(source_path, conn=conn)
        if not state:
            return None
        doc_id = state.get("doc_id")
        return str(doc_id) if doc_id is not None else None

    def upsert_doc(
        self,
        doc_id: str,
        source_path: str,
        *,
        file_size: int | None = None,
        file_mtime_ns: int | None = None,
        conn: sqlite3.Connection | None = None,
        commit: bool = True,
    ) -> str:
        now = int(time.time())
        owns_conn = conn is None
        conn = conn or self._connect()
        try:
            conn.execute(
                """
                INSERT INTO documents (
                    doc_id,
                    source_path,
                    created_at,
                    updated_at,
                    file_size,
                    file_mtime_ns
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(doc_id) DO UPDATE SET
                    source_path = excluded.source_path,
                    updated_at = excluded.updated_at,
                    file_size = excluded.file_size,
                    file_mtime_ns = excluded.file_mtime_ns
                """,
                (doc_id, source_path, now, now, file_size, file_mtime_ns),
            )
            if commit:
                conn.commit()
            return doc_id
        finally:
            if owns_conn:
                conn.close()

    def delete_chunks_by_doc(
        self,
        doc_id: str,
        *,
        conn: sqlite3.Connection | None = None,
        commit: bool = True,
    ) -> List[int]:
        owns_conn = conn is None
        conn = conn or self._connect()
        try:
            rows = conn.execute(
                "SELECT id FROM chunks WHERE doc_id = ? ORDER BY id ASC", (doc_id,)
            ).fetchall()
            ids = [row["id"] for row in rows]
            conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
            conn.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
            if commit:
                conn.commit()
            return ids
        finally:
            if owns_conn:
                conn.close()

    def insert_chunks(
        self,
        doc_id: str,
        chunks: List[Dict[str, object]],
        *,
        conn: sqlite3.Connection | None = None,
        commit: bool = True,
    ) -> List[int]:
        now = int(time.time())
        owns_conn = conn is None
        conn = conn or self._connect()
        try:
            rows = [
                (
                    doc_id,
                    idx,
                    chunk["text"],
                    chunk.get("line_start"),
                    chunk.get("line_end"),
                    now,
                )
                for idx, chunk in enumerate(chunks, start=1)
            ]
            conn.executemany(
                """
                INSERT INTO chunks (doc_id, chunk_id, text, line_start, line_end, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            id_rows = conn.execute(
                "SELECT id FROM chunks WHERE doc_id = ? ORDER BY chunk_id ASC",
                (doc_id,),
            ).fetchall()
            ids = [row["id"] for row in id_rows]
            if commit:
                conn.commit()
            return ids
        finally:
            if owns_conn:
                conn.close()

    def delete_chunks_by_ids(
        self,
        ids: Iterable[int],
        *,
        conn: sqlite3.Connection | None = None,
        commit: bool = True,
    ) -> None:
        ids_list = list(ids)
        if not ids_list:
            return
        owns_conn = conn is None
        conn = conn or self._connect()
        try:
            placeholders = ",".join(["?"] * len(ids_list))
            conn.execute(f"DELETE FROM chunks WHERE id IN ({placeholders})", ids_list)
            if commit:
                conn.commit()
        finally:
            if owns_conn:
                conn.close()

    def fetch_chunks_by_ids(self, ids: Iterable[int]) -> Dict[int, Dict[str, object]]:
        ids_list = list(ids)
        if not ids_list:
            return {}
        conn = self._connect()
        placeholders = ",".join(["?"] * len(ids_list))
        rows = conn.execute(
            f"""
            SELECT c.id, c.doc_id, c.chunk_id, c.text, c.line_start, c.line_end, d.source_path
            FROM chunks c
            JOIN documents d ON c.doc_id = d.doc_id
            WHERE c.id IN ({placeholders})
            """,
            ids_list,
        ).fetchall()
        conn.close()
        result = {}
        for row in rows:
            result[row["id"]] = {
                "doc_id": row["doc_id"],
                "chunk_id": row["chunk_id"],
                "text": row["text"],
                "line_start": row["line_start"],
                "line_end": row["line_end"],
                "source_path": row["source_path"],
            }
        return result

    def iter_all_chunks(self) -> List[Dict[str, object]]:
        conn = self._connect()
        rows = conn.execute(
            """
            SELECT c.id, c.doc_id, c.chunk_id, c.text, c.line_start, c.line_end, d.source_path
            FROM chunks c
            JOIN documents d ON c.doc_id = d.doc_id
            ORDER BY c.id ASC
            """
        ).fetchall()
        conn.close()
        return [
            {
                "id": row["id"],
                "doc_id": row["doc_id"],
                "chunk_id": row["chunk_id"],
                "text": row["text"],
                "line_start": row["line_start"],
                "line_end": row["line_end"],
                "source_path": row["source_path"],
            }
            for row in rows
        ]

    def stats(self) -> Dict[str, int]:
        conn = self._connect()
        doc_count = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        chunk_count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        conn.close()
        return {"documents": doc_count, "chunks": chunk_count}
