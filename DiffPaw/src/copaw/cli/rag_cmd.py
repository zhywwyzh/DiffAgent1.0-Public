# -*- coding: utf-8 -*-
from __future__ import annotations

import json
from pathlib import Path

import click

from ..rag.bootstrap import warmup_rag
from ..rag.service import get_rag_service

DEFAULT_PATTERNS = ("*.md", "*.txt", "*.docx") #暂时只支持这三种类型的文件


@click.group("rag")
def rag_group() -> None:
    """RAG management commands."""


def _expand_source_paths(
    source_paths: tuple[str, ...],
    *,
    recursive: bool,
    patterns: tuple[str, ...],
) -> list[str]:
    collected: list[str] = []
    seen: set[str] = set()

    for raw_path in source_paths:
        path = Path(raw_path).expanduser()
        if not path.exists():
            raise click.ClickException(f"Path not found: {raw_path}")

        candidates: list[Path] = []
        if path.is_file():
            candidates = [path]
        elif path.is_dir():
            for pattern in patterns:
                iterator = path.rglob(pattern) if recursive else path.glob(pattern)
                candidates.extend(p for p in iterator if p.is_file())
        else:
            raise click.ClickException(f"Unsupported path type: {raw_path}")

        for candidate in sorted(candidates):
            resolved = str(candidate.resolve())
            if resolved not in seen:
                seen.add(resolved)
                collected.append(resolved)

    return collected


@rag_group.command("ingest")
@click.argument("source_path")
@click.option("--doc-id", default=None, help="Optional document id")
@click.option("--chunk-size", type=int, default=None)
@click.option("--chunk-overlap", type=int, default=None)
@click.option(
    "--skip-unchanged/--force",
    default=True,
    show_default=True,
    help="Skip files whose size and mtime did not change.",
)
def ingest_cmd(
    source_path: str,
    doc_id: str | None,
    chunk_size: int | None,
    chunk_overlap: int | None,
    skip_unchanged: bool,
) -> None:
    """Ingest a local file into the RAG index."""
    service = get_rag_service()
    try:
        resp = service.ingest(
            source_path=source_path,
            doc_id=doc_id,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            skip_unchanged=skip_unchanged,
        )
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(resp.model_dump(mode="json"), ensure_ascii=False, indent=2))


@rag_group.command("ingest-many")
@click.argument("source_paths", nargs=-1, required=True)
@click.option(
    "--recursive/--no-recursive",
    default=True,
    show_default=True,
    help="Recursively scan directories.",
)
@click.option(
    "--pattern",
    "patterns",
    multiple=True,
    default=DEFAULT_PATTERNS,
    show_default=True,
    help="Glob pattern(s) used when a source path is a directory.",
)
@click.option("--max-workers", type=int, default=None, help="Prepare-phase worker count.")
@click.option(
    "--commit-chunk-batch",
    type=int,
    default=None,
    help="Flush threshold in number of chunks.",
)
@click.option("--chunk-size", type=int, default=None)
@click.option("--chunk-overlap", type=int, default=None)
@click.option(
    "--continue-on-error",
    is_flag=True,
    default=False,
    help="Skip bad files instead of aborting the whole batch.",
)
@click.option(
    "--skip-unchanged/--force",
    default=True,
    show_default=True,
    help="Skip files whose size and mtime did not change.",
)
def ingest_many_cmd(
    source_paths: tuple[str, ...],
    recursive: bool,
    patterns: tuple[str, ...],
    max_workers: int | None,
    commit_chunk_batch: int | None,
    chunk_size: int | None,
    chunk_overlap: int | None,
    continue_on_error: bool,
    skip_unchanged: bool,
) -> None:
    """Batch ingest files or directories into the RAG index."""
    service = get_rag_service()
    expanded_paths = _expand_source_paths(
        source_paths,
        recursive=recursive,
        patterns=patterns,
    )
    if not expanded_paths:
        raise click.ClickException("No matching files found.")

    def _on_progress(done: int, total: int, source_path: str) -> None:
        click.echo(f"[{done}/{total}] {source_path}", err=True)

    def _on_error(source_path: str, exc: Exception) -> None:
        click.echo(f"[ERROR] {source_path}: {exc}", err=True)

    try:
        responses = service.ingest_many(
            source_paths=expanded_paths,
            max_workers=max_workers,
            commit_chunk_batch=commit_chunk_batch,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            continue_on_error=continue_on_error,
            skip_unchanged=skip_unchanged,
            progress_callback=_on_progress,
            error_callback=_on_error,
        )
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc

    payload = {
        "files_requested": len(expanded_paths),
        "files_processed": len(responses),
        "files_ingested": sum(1 for item in responses if item.chunks_added > 0),
        "files_skipped": sum(1 for item in responses if item.chunks_added == 0),
        "total_chunks_added": sum(item.chunks_added for item in responses),
        "results": [item.model_dump(mode="json") for item in responses],
    }
    click.echo(json.dumps(payload, ensure_ascii=False, indent=2))


@rag_group.command("retrieve")
@click.option("--query", required=True, help="Search query")
@click.option("--top-k", type=int, default=None)
@click.option("--filter-doc-id", multiple=True, help="Filter by doc_id")
@click.option(
    "--filter-source-path",
    multiple=True,
    help="Filter by source_path",
)
def retrieve_cmd(
    query: str,
    top_k: int | None,
    filter_doc_id: tuple[str, ...],
    filter_source_path: tuple[str, ...],
) -> None:
    """Retrieve snippets from the RAG index."""
    service = get_rag_service()
    filters = {}
    if filter_doc_id:
        filters["doc_id"] = list(filter_doc_id)
    if filter_source_path:
        filters["source_path"] = list(filter_source_path)
    try:
        resp = service.retrieve(
            query=query,
            top_k=top_k,
            filters=filters or None,
        )
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(resp.model_dump(mode="json"), ensure_ascii=False, indent=2))


@rag_group.command("answer")
@click.option("--query", required=True, help="User question")
@click.option("--top-k", type=int, default=None)
@click.option("--system-prompt", default=None)
@click.option("--llm-model", default=None)
@click.option("--max-tokens", type=int, default=None)
@click.option("--filter-doc-id", multiple=True)
@click.option("--filter-source-path", multiple=True)
def answer_cmd(
    query: str,
    top_k: int | None,
    system_prompt: str | None,
    llm_model: str | None,
    max_tokens: int | None,
    filter_doc_id: tuple[str, ...],
    filter_source_path: tuple[str, ...],
) -> None:
    """Answer a query using RAG (retrieve + generate)."""
    service = get_rag_service()
    filters = {}
    if filter_doc_id:
        filters["doc_id"] = list(filter_doc_id)
    if filter_source_path:
        filters["source_path"] = list(filter_source_path)
    try:
        payload = service.answer(
            query=query,
            top_k=top_k,
            filters=filters or None,
            system_prompt=system_prompt,
            llm_model=llm_model,
            max_tokens=max_tokens,
        )
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(payload, ensure_ascii=False, indent=2))


@rag_group.command("stats")
def stats_cmd() -> None:
    """Show RAG index stats."""
    service = get_rag_service()
    try:
        resp = service.stats()
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(resp.model_dump(mode="json"), ensure_ascii=False, indent=2))


@rag_group.command("rebuild")
def rebuild_cmd() -> None:
    """Rebuild FAISS index from metadata."""
    service = get_rag_service()
    try:
        resp = service.rebuild()
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(resp.model_dump(mode="json"), ensure_ascii=False, indent=2))


@rag_group.command("warmup")
def warmup_cmd() -> None:
    """Run auto-ingest based on RAG_AUTO_INGEST settings."""
    try:
        result = warmup_rag()
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(result, ensure_ascii=False, indent=2))
