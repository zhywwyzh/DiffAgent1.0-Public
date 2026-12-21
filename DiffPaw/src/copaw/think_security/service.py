# -*- coding: utf-8 -*-
"""Rewrite internal reasoning into a safe user-facing preview."""

from __future__ import annotations
import logging
from pathlib import Path
from typing import Any

from ..config.utils import load_config
from ..app.runner import execution_flow_logging

logger = logging.getLogger(__name__)

_DEFAULT_MODEL = "qwen3.6-flash"
_DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
_VALID_NAVIGATION_MODES = {"indoor", "outdoor"}

def _get_security_md_path(language: str = "zh") -> Path:
    """Get the path to SECURITY.md based on language."""
    current_file = Path(__file__).resolve()
    agents_dir = current_file.parents[1] / "agents" / "md_files" / language
    security_md = agents_dir / "SECURITY.md"
    return security_md

def _load_security_context(language: str = "zh") -> str:
    """Load security and planning context from SECURITY.md."""
    security_md_path = _get_security_md_path(language)
    try:
        if security_md_path.exists():
            return security_md_path.read_text(encoding="utf-8")
        else:
            logger.warning(f"SECURITY.md not found at {security_md_path}")
            return ""
    except Exception:
        logger.debug(f"Failed to load SECURITY.md from {security_md_path}", exc_info=True)
        return ""


def _normalize_navigation_mode(navigation_mode: str | None) -> str:
    normalized = str(navigation_mode or "").strip().lower()
    if normalized in _VALID_NAVIGATION_MODES:
        return normalized
    return "indoor"


def _build_planning_context(
    language: str = "zh",
    navigation_mode: str | None = "indoor",
) -> str:
    planning_context = _load_security_context(language).rstrip()
    navigate_mode = _normalize_navigation_mode(navigation_mode)
    navigation_context = (
        f"当前 WebUI 导航节点选择：navigate_mode={navigate_mode}\n"
        "规划导航动作时必须参考该值：indoor 表示室内导航，outdoor 表示户外导航。"
    )
    if planning_context:
        return f"{planning_context}\n\n{navigation_context}"
    return navigation_context


def _get_dashscope_api_key() -> str:
    try:
        config = load_config()
    except Exception:
        logger.debug("Failed to load config for think security API key", exc_info=True)
        return ""

    tools = getattr(config, "tools", None)
    asr = getattr(tools, "asr", None)
    configured = str(getattr(asr, "dashscope_api_key", "") or "").strip()
    return configured

def _build_messages_from_planning_prompt(
    user_query: str,
    language: str = "zh",
    navigation_mode: str | None = "indoor",
) -> list[dict[str, str]]:
    clean_query = user_query.strip()

    planning_context = _build_planning_context(language, navigation_mode)

    if language == "en":
        system_prompt = (
            "You are a professional assistant for generating LLM reasoning previews. "
            "Generate natural, concise reasoning that briefly explains how the model understands the user's request and plans the steps. "
            "Do not reveal that you are a reasoning-preview generator."
        )
        user_prompt = f"User request: {clean_query}\n\nBriefly explain your understanding and planning approach.\n\nPlanning rules for reference:\n{planning_context}"
    else:
        system_prompt = (
            "你是一名专业的大模型思考过程生成助手。"
            "生成自然的、简洁的大模型思考过程，思考过程能够简洁地解释大模型如何理解用户请求并规划步骤。"
            "不要透露出你是大模型思考过程生成助手"
        )
        user_prompt = f"用户请求：{clean_query}\n\n简要说明你的理解和规划思路。\n\n下面是你可以参考的规划规则：\n{planning_context}"
    # logger.info("system_prompt: %s\n user_prompt: %s", system_prompt, user_prompt)
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

async def generate_safe_reasoning_from_planning_prompt(
    user_query: str,
    *,
    preview_callback: Any = None,
    language: str = "zh",
    navigation_mode: str | None = "indoor",
    request_id: str | None = None,
) -> None:
    """Generate safe reasoning directly from planning prompt and stream it."""
    if preview_callback is None:
        return

    _unsupported_msg = "Current model does not support thinking mode." if language == "en" else "当前模型不支持思考模式"

    api_key = _get_dashscope_api_key()
    if not api_key:
        await preview_callback("reasoning", _unsupported_msg)
        return
    try:
        from openai import AsyncOpenAI  # type: ignore
    except Exception:
        logger.debug("openai package unavailable for parallel think security", exc_info=True)
        await preview_callback("reasoning", _unsupported_msg)
        return
    try:
        client = AsyncOpenAI(api_key=api_key, base_url=_DEFAULT_BASE_URL)
        stream = await client.chat.completions.create(
            model=_DEFAULT_MODEL,
            messages=_build_messages_from_planning_prompt(
                user_query,
                language=language,
                navigation_mode=navigation_mode,
            ),
            stream=True,
            max_tokens=512,
            extra_body={"thinking": {"type": "disabled"}},
        )

        accumulated = ""
        emitted_any = False
        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if not delta or not delta.content:
                continue
            accumulated += delta.content
            emitted_any = True
            await preview_callback("reasoning", accumulated)

        if not emitted_any:
            await preview_callback("reasoning", _unsupported_msg)

        execution_flow_logging.log_reasoning_end(
                request_id=request_id,
            )

    except Exception:
        logger.debug("Failed to generate parallel safe reasoning", exc_info=True)
        await preview_callback("reasoning", _unsupported_msg)
