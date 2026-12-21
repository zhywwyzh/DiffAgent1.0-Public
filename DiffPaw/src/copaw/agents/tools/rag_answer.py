# -*- coding: utf-8 -*-
"""Document RAG answer tool.

This tool wraps the already-working CLI path:
    python -m copaw rag answer --query ... --top-k ...
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from typing import Any

from agentscope.message import TextBlock
from agentscope.tool import ToolResponse

logger = logging.getLogger(__name__)


def _extract_json_dict(raw: str) -> dict[str, Any]:
    """Parse the first valid JSON object from mixed stdout text."""
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(raw):
        if ch != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(raw[idx:])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    raise ValueError("Failed to parse JSON payload from `copaw rag answer` output.")


def _format_citations(citations: list[dict[str, Any]]) -> str:
    if not citations:
        return "No citations returned."

    lines = ["Sources:"]
    for i, item in enumerate(citations, 1):
        source = (
            item.get("doc_id")
            or item.get("source_path")
            or item.get("chunk_id")
            or "unknown"
        )

        meta = []
        line_start = item.get("line_start")
        line_end = item.get("line_end")
        score = item.get("score")

        if line_start is not None and line_end is not None:
            meta.append(f"lines {line_start}-{line_end}")
        if isinstance(score, (int, float)):
            meta.append(f"score={score:.3f}")

        suffix = f" ({', '.join(meta)})" if meta else ""
        lines.append(f"[{i}] {source}{suffix}")

    return "\n".join(lines)


def create_rag_answer_tool():
    async def rag_answer(
        query: str,
        top_k: int = 5,
    ) -> ToolResponse:
        """
        Search the document RAG knowledge base and answer from retrieved evidence.

        Use this for:
        - PX4 docs
        - planner docs
        - parameter docs
        - private project docs
        - README / manual / configuration questions
        - questions like:
          * "use rag"
          * "根据文档"
          * "PX4 文档里怎么说"
          * "为什么这个参数要这样配置"

        Do NOT use this for prior work history, remembered dates, user
        preferences, or long-term memory. For those, use
        `search_long_term_memory`.
        """
        q = (query or "").strip()
        if not q:
            return ToolResponse(
                content=[
                    TextBlock(
                        type="text",
                        text="Error: query is empty.",
                    ),
                ],
            )

        cmd = [
            sys.executable,
            "-m",
            "copaw",
            "rag",
            "answer",
            "--query",
            q,
            "--top-k",
            str(max(1, int(top_k))),
        ]

        logger.info("Running document RAG tool via CLI: %s", cmd)

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(),
                timeout=180,
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            return ToolResponse(
                content=[
                    TextBlock(
                        type="text",
                        text="Error: rag_answer timed out.",
                    ),
                ],
            )

        stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr = stderr_bytes.decode("utf-8", errors="replace").strip()

        if proc.returncode != 0:
            msg = f"Error: rag_answer failed with exit code {proc.returncode}."
            if stderr:
                msg += f"\n\nstderr:\n{stderr}"
            elif stdout:
                msg += f"\n\nstdout:\n{stdout}"

            return ToolResponse(
                content=[
                    TextBlock(
                        type="text",
                        text=msg,
                    ),
                ],
            )

        try:
            payload = _extract_json_dict(stdout)
        except Exception as exc:  # pylint: disable=broad-except
            logger.warning(
                "Failed to parse rag_answer output: %s",
                exc,
                exc_info=True,
            )
            raw = stdout or stderr or "<empty>"
            return ToolResponse(
                content=[
                    TextBlock(
                        type="text",
                        text=(
                            "Error: failed to parse rag_answer output.\n\n"
                            f"{raw}"
                        ),
                    ),
                ],
            )

        answer = (payload.get("answer") or "").strip()
        citations = payload.get("citations") or []
        retrieval_query = payload.get("retrieval_query")

        parts = []
        if retrieval_query:
            parts.append(f"Retrieval query: {retrieval_query}")
        if answer:
            parts.append(answer)
        if citations:
            parts.append(_format_citations(citations))
        else:
            parts.append("No citations returned.")

        return ToolResponse(
            content=[
                TextBlock(
                    type="text",
                    text="\n\n".join(parts).strip(),
                ),
            ],
        )

    rag_answer.__name__ = "rag_answer"
    rag_answer.__qualname__ = "rag_answer"
    return rag_answer