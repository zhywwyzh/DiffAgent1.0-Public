# -*- coding: utf-8 -*-
"""Helpers for ephemeral runtime context injected on the current turn only."""

from __future__ import annotations

from typing import Any


RUNTIME_CTX_TAG = "[RUNTIME_CTX]"  # modify: 统一前后端的运行时上下文标记，用于识别待剥离前缀


def strip_runtime_header_from_text(text: str) -> str:
    """Strip one leading runtime context line from text."""
    if not text.startswith(RUNTIME_CTX_TAG):
        return text

    first_newline = text.find("\n")
    if first_newline == -1:
        return ""
    return text[first_newline + 1 :].lstrip("\n")


# ##MODIFTY: 新增消息级剥离函数，支持字符串和块结构两种消息内容
def _strip_runtime_header_from_message(msg: Any) -> None:
    """Strip runtime context marker from a user message in-place."""
    content = getattr(msg, "content", None)
    if isinstance(content, str):
        msg.content = strip_runtime_header_from_text(content)
        return

    if not isinstance(content, list):
        return

    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str):
                block["text"] = strip_runtime_header_from_text(text)
            break


# ##MODIFTY: 新增会话保存前清洗函数，确保运行时上下文头不被持久化进历史记忆
def strip_runtime_header_from_agent_memory(agent: Any) -> None:
    """Remove ephemeral runtime context from memory before session save."""
    memory = getattr(agent, "memory", None)
    content = getattr(memory, "content", None)
    if not isinstance(content, list):
        return

    for item in content:
        msg = item[0] if isinstance(item, (tuple, list)) and item else item
        role = getattr(msg, "role", None)
        if role == "user":
            _strip_runtime_header_from_message(msg)
