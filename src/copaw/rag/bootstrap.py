from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Dict, List

from copaw.rag.ingest.loader import SUPPORTED_EXTENSIONS

logger = logging.getLogger("rag")


def _parse_paths(raw: str) -> List[Path]:
    paths: List[Path] = []
    for item in raw.split(","):
        value = item.strip()
        if value:
            paths.append(Path(value).expanduser())
    return paths


def _iter_doc_files(path: Path) -> List[Path]:
    if path.is_file():
        return [path]
    if path.is_dir():
        return [p for p in path.rglob("*") if p.suffix.lower() in SUPPORTED_EXTENSIONS]
    return []


def warmup_rag() -> Dict[str, int]:
    auto_flag = os.getenv("RAG_AUTO_INGEST")
    if auto_flag is None:
        auto_flag = os.getenv("RAG_AUTO_INSERT")
        if auto_flag is not None:
            logger.warning("RAG_AUTO_INSERT is deprecated; use RAG_AUTO_INGEST instead.")
    paths_env = os.getenv("RAG_AUTO_INGEST_PATHS", "").strip()
    if auto_flag != "1" and not paths_env:
        return {"files": 0, "ingested": 0}

    from copaw.rag.service import get_rag_service

    service = get_rag_service()
    settings = service.settings

    if paths_env:
        paths = _parse_paths(paths_env)
    else:
        paths = [settings.docs_dir]

    if not paths:
        return {"files": 0, "ingested": 0}

    files: List[Path] = []
    for path in paths:
        files.extend(_iter_doc_files(path))

    ingested = 0
    for file_path in files:
        if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        try:
            service.ingest(str(file_path))
            ingested += 1
        except Exception as exc:
            logger.warning("RAG ingest failed for %s: %s", file_path, exc)

    logger.info("RAG warmup completed, files=%d ingested=%d", len(files), ingested)
    return {"files": len(files), "ingested": ingested}
