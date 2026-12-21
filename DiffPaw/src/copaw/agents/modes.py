# -*- coding: utf-8 -*-
"""Runtime agent mode helpers."""
from __future__ import annotations

from typing import Literal

AgentMode = Literal["general", "drone", "coding"]
UiMode = Literal["normal", "flight", "coding"]


def resolve_agent_mode(
    *,
    coding_mode_enabled: bool,
    plan_confirm_enabled: bool,
) -> AgentMode:
    """Resolve the backend agent mode from runtime mode flags."""
    if coding_mode_enabled:
        return "coding"
    if plan_confirm_enabled:
        return "drone"
    return "general"


def resolve_ui_mode(agent_mode: AgentMode) -> UiMode:
    """Map backend mode names to Console UI mode names."""
    if agent_mode == "coding":
        return "coding"
    if agent_mode == "drone":
        return "flight"
    return "normal"
