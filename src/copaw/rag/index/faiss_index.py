from __future__ import annotations

from pathlib import Path
from typing import Iterable, Tuple

try:  # pragma: no cover - optional dependency
    import faiss
except ImportError as exc:  # pragma: no cover - optional dependency
    faiss = None
    _FAISS_IMPORT_ERROR = exc
import numpy as np


class FaissIndex:
    def __init__(self, dim: int, index_path: Path) -> None:
        if faiss is None:  # pragma: no cover - optional dependency
            raise RuntimeError(
                "faiss-cpu is required for RAG indexing. Install with "
                "`pip install 'copaw[rag]'`.",
            ) from _FAISS_IMPORT_ERROR
        self.dim = dim
        self.index_path = index_path
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        if self.index_path.exists():
            self.index = faiss.read_index(str(self.index_path))
        else:
            base = faiss.IndexFlatIP(self.dim)
            self.index = faiss.IndexIDMap2(base)

    @property
    def size(self) -> int:
        return int(self.index.ntotal)

    def add(self, vectors: np.ndarray, ids: Iterable[int]) -> None:
        if vectors.size == 0:
            return
        vecs = vectors.astype("float32")
        id_array = np.array(list(ids), dtype="int64")
        if vecs.shape[0] != id_array.shape[0]:
            raise ValueError("vectors and ids must have the same length")
        self.index.add_with_ids(vecs, id_array)

    def remove(self, ids: Iterable[int]) -> None:
        ids_list = list(ids)
        if not ids_list:
            return
        id_array = np.array(ids_list, dtype="int64")
        self.index.remove_ids(id_array)

    def search(self, vector: np.ndarray, top_k: int) -> Tuple[np.ndarray, np.ndarray]:
        if vector.ndim == 1:
            vector = vector.reshape(1, -1)
        scores, ids = self.index.search(vector.astype("float32"), top_k)
        return scores, ids

    def persist(self) -> None:
        faiss.write_index(self.index, str(self.index_path))
