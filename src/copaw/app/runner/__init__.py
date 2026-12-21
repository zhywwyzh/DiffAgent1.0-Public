# -*- coding: utf-8 -*-
"""Runner module with chat manager for coordinating repository."""
from .api import router
from .manager import ChatManager
from .models import (
    ChatSpec,
    ChatHistory,
    ChatsFile,
)
from .repo import (
    BaseChatRepository,
    JsonChatRepository,
)


def __getattr__(name: str):
    """Lazily load heavyweight exports for lightweight submodule imports."""
    if name == "AgentRunner":
        from .runner import AgentRunner

        return AgentRunner
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    # Core classes
    "AgentRunner",
    "ChatManager",
    # API
    "router",
    # Models
    "ChatSpec",
    "ChatHistory",
    "ChatsFile",
    # Chat Repository
    "BaseChatRepository",
    "JsonChatRepository",
]
