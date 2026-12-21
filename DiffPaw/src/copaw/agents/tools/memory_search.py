# -*- coding: utf-8 -*-
"""Tools for long-term memory search only."""

from __future__ import annotations

from agentscope.message import TextBlock
from agentscope.tool import ToolResponse


def _create_bound_memory_search_tool(
    memory_manager,
    *,
    tool_name: str,
):
    """Create a bound memory-search tool with a custom public name."""

    async def _tool(
        query: str,
        max_results: int = 5,
        min_score: float = 0.1,
    ) -> ToolResponse:
        """
        Search long-term memory only: MEMORY.md and memory/*.md.

        Use this tool only for:
        - prior work
        - remembered decisions
        - user preferences
        - dates / people / todos
        - facts explicitly written into MEMORY.md or memory/*.md

        Do NOT use this tool for:
        - PX4 docs
        - planner docs
        - parameter explanation
        - project documentation
        - private RAG knowledge-base questions

        For documentation / knowledge-base questions, use `rag_answer`.
        """
        if memory_manager is None:
            return ToolResponse(
                content=[
                    TextBlock(
                        type="text",
                        text="Error: Memory manager is not enabled.",
                    ),
                ],
            )

        try:
            return await memory_manager.memory_search(
                query=query,
                max_results=max_results,
                min_score=min_score,
            )
        except Exception as e:
            return ToolResponse(
                content=[
                    TextBlock(
                        type="text",
                        text=f"Error: Memory search failed due to\n{e}",
                    ),
                ],
            )

    _tool.__name__ = tool_name
    _tool.__qualname__ = tool_name
    return _tool


def create_memory_search_tool(memory_manager):
    """Backward-compatible legacy name."""
    return _create_bound_memory_search_tool(
        memory_manager,
        tool_name="memory_search",
    )


def create_long_term_memory_search_tool(memory_manager):
    """Preferred explicit name for Agent tool routing."""
    return _create_bound_memory_search_tool(
        memory_manager,
        tool_name="search_long_term_memory",
    )