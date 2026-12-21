# -*- coding: utf-8 -*-
# flake8: noqa: E501
"""System prompt building utilities.

This module provides utilities for building system prompts from
markdown configuration files in the working directory.
"""
import logging
from pathlib import Path

from .modes import AgentMode

logger = logging.getLogger(__name__)

# Default fallback prompt
DEFAULT_SYS_PROMPT = """
You are a UAV mission assistant.
You can chat naturally, use tools, and when the user asks for a drone task,
convert the request into a stable sequence of executable subtasks.
"""

DEFAULT_SAFETY_PROMPT = """
You are the CoPaw UAV safety judge.
Decide whether a flight-related user request is safe enough to proceed.
Decide whether it should be refused.
Perform safety judgement only, not task planning.
"""

DEFAULT_PLANNING_MODE_PROMPT = """
你现在处于 planning-only 模式。
把用户输入当作飞行任务规划请求处理，只输出规划结果。
"""

DEFAULT_PLANNING_STRICT_FORMAT_PROMPT = """
请严格遵循固定结构输出规划结果。
"""

DEFAULT_PLAN_REVIEW_PROMPT = """
你现在处于 plan-review 模式。
只输出修正后的 ExecutionPlan JSON。
"""

DEFAULT_FOLLOWUP_REPLANNING_PROMPT = """
你现在处于 followup-replanning 模式。
只规划剩余步骤，并输出 ExecutionPlan JSON。
"""

DEFAULT_SAFETY_JUDGE_PROMPT = """
你现在处于 flight-safety-judge 模式。
只输出 {"safe": true|false, "reason": "..."} JSON。
"""

# Backward compatibility alias
SYS_PROMPT = DEFAULT_SYS_PROMPT
SAFETY_PROMPT = DEFAULT_SAFETY_PROMPT


class PromptConfig:
    """Configuration for system prompt building."""

    # Define file loading order: (filename, required)
    FILE_ORDER = [
        ("AGENTS.md", True),
        ("SOUL.md", True),
        ("PROFILE.md", False),
    ]


class SafetyPromptConfig:
    """Configuration for safety prompt building."""

    FILE_ORDER = [
        ("SAFETY.md", True),
    ]


class PromptBuilder:
    """Builder for constructing system prompts from markdown files."""

    def __init__(
        self,
        working_dir: Path,
        *,
        file_order: list[tuple[str, bool]] | None = None,
        default_prompt: str = DEFAULT_SYS_PROMPT,
        fallback_dir: Path | None = None,
    ):
        """Initialize prompt builder.

        Args:
            working_dir: Directory containing markdown configuration files
        """
        self.working_dir = working_dir
        self.file_order = file_order or PromptConfig.FILE_ORDER
        self.default_prompt = default_prompt
        self.fallback_dir = fallback_dir
        self.prompt_parts = []
        self.loaded_count = 0

    def _resolve_file_path(self, filename: str) -> Path:
        """Resolve prompt file path with optional packaged fallback."""
        file_path = self.working_dir / filename
        if file_path.exists() or self.fallback_dir is None:
            return file_path

        fallback_path = self.fallback_dir / filename
        if fallback_path.exists():
            logger.debug(
                "Using fallback prompt file %s from %s",
                filename,
                fallback_path,
            )
            return fallback_path
        return file_path

    def _load_file(self, filename: str, required: bool) -> bool:
        """Load a single markdown file.

        Args:
            filename: Name of the file to load
            required: Whether the file is required

        Returns:
            True if file was loaded successfully, False otherwise
        """
        file_path = self._resolve_file_path(filename)

        if not file_path.exists():
            if required:
                logger.warning(
                    "%s not found in prompt directories (working=%s fallback=%s), using default prompt",
                    filename,
                    self.working_dir,
                    self.fallback_dir,
                )
                return False
            else:
                logger.debug("Optional file %s not found, skipping", filename)
                return True  # Not an error for optional files

        try:
            content = file_path.read_text(encoding="utf-8").strip()

            # Remove YAML frontmatter if present
            if content.startswith("---"):
                parts = content.split("---", 2)
                if len(parts) >= 3:
                    content = parts[2].strip()

            if content:
                if self.prompt_parts:  # Add separator if not first section
                    self.prompt_parts.append("")
                # Add section header with filename
                self.prompt_parts.append(f"# {filename}")
                self.prompt_parts.append("")
                self.prompt_parts.append(content)
                self.loaded_count += 1
                logger.debug("Loaded %s", filename)
            else:
                logger.debug("Skipped empty file: %s", filename)

            return True

        except Exception as e:
            if required:
                logger.error(
                    "Failed to read required file %s: %s",
                    filename,
                    e,
                    exc_info=True,
                )
                return False
            else:
                logger.warning(
                    "Failed to read optional file %s: %s",
                    filename,
                    e,
                )
                return True  # Not fatal for optional files

    def build(self) -> str:
        """Build the system prompt from markdown files.

        Returns:
            Constructed system prompt string
        """
        for filename, required in self.file_order:
            if not self._load_file(filename, required):
                # Required file failed to load
                return self.default_prompt

        if not self.prompt_parts:
            logger.warning("No content loaded from working directory")
            return self.default_prompt

        # Join all parts with double newlines
        final_prompt = "\n\n".join(self.prompt_parts)

        logger.debug(
            "System prompt built from %d file(s), total length: %d chars",
            self.loaded_count,
            len(final_prompt),
        )

        return final_prompt


def _resolve_prompt_language(default: str = "zh") -> str:
    """Resolve configured MD file language."""
    try:
        from ..config import load_config

        config = load_config()
        language = (
            getattr(config.agents, "installed_md_files_language", None)
            or getattr(config.agents, "language", None)
            or default
        )
    except Exception:
        logger.debug("Failed to load config for prompt language", exc_info=True)
        return default

    normalized = str(language).strip().lower()
    return "zh" if normalized.startswith("zh") else "en"


def _strip_yaml_frontmatter(content: str) -> str:
    """Strip optional YAML frontmatter from markdown prompt content."""
    normalized = content.strip()
    if normalized.startswith("---"):
        parts = normalized.split("---", 2)
        if len(parts) >= 3:
            normalized = parts[2].strip()
    return normalized


def normalize_agent_mode(
    agent_mode: str | None = None,
    *,
    flight_mode: bool | None = None,
) -> AgentMode:
    """Normalize the runtime agent mode while preserving flight_mode compatibility."""
    if agent_mode:
        normalized = str(agent_mode).strip().lower()
        aliases = {
            "normal": "general",
            "flight": "drone",
            "flying": "drone",
        }
        normalized = aliases.get(normalized, normalized)
        if normalized in {"general", "drone", "coding"}:
            return normalized  # type: ignore[return-value]
        logger.warning("Unknown agent mode %s, falling back to general", agent_mode)
        return "general"

    return "drone" if flight_mode else "general"


def _resolve_mode_working_dir(agent_mode: AgentMode, language: str) -> Path:
    """Return ~/.copaw/{mode}-{lang}/ directory for the given mode and language."""
    from ..constant import WORKING_DIR

    return Path(WORKING_DIR) / f"{agent_mode}-{language}"


def _resolve_mode_fallback_dir(agent_mode: AgentMode, language: str) -> Path | None:
    """Return packaged prompt fallback dir for a mode/language."""
    md_files_root = Path(__file__).parent / "md_files"
    fallback_dir = md_files_root / language / agent_mode
    if fallback_dir.exists():
        return fallback_dir

    english_fallback_dir = md_files_root / "en" / agent_mode
    if english_fallback_dir.exists():
        return english_fallback_dir
    return None


def _load_prompt_file_from_working_dir(
    *,
    filename: str,
    default_prompt: str,
    flight_mode: bool = True,
    agent_mode: str | None = None,
) -> str:
    """Load a single markdown prompt file from the mode working dir."""
    language = _resolve_prompt_language()
    mode = normalize_agent_mode(agent_mode, flight_mode=flight_mode)
    working_dir = _resolve_mode_working_dir(mode, language)
    file_path = working_dir / filename

    if not file_path.exists():
        fallback_dir = _resolve_mode_fallback_dir(mode, language)
        fallback_path = fallback_dir / filename if fallback_dir else None
        if fallback_path is None or not fallback_path.exists():
            logger.warning("%s not found in %s, using default prompt", filename, working_dir)
            return default_prompt
        file_path = fallback_path

    try:
        content = _strip_yaml_frontmatter(file_path.read_text(encoding="utf-8"))
    except Exception:
        logger.warning("Failed to read prompt file %s, using default prompt", file_path, exc_info=True)
        return default_prompt

    return content or default_prompt


def _build_prompt_from_working_dir(
    *,
    file_order: list[tuple[str, bool]],
    default_prompt: str,
    flight_mode: bool = True,
    language: str | None = None,
    agent_mode: str | None = None,
) -> str:
    """Build a prompt from the mode working dir (~/.copaw/{mode}-{lang}/)."""
    resolved_language = language if language else _resolve_prompt_language()
    mode = normalize_agent_mode(agent_mode, flight_mode=flight_mode)
    working_dir = _resolve_mode_working_dir(mode, resolved_language)
    builder = PromptBuilder(
        working_dir=working_dir,
        file_order=file_order,
        default_prompt=default_prompt,
        fallback_dir=_resolve_mode_fallback_dir(mode, resolved_language),
    )
    return builder.build()


def build_system_prompt_from_working_dir(
    flight_mode: bool = True,
    language: str | None = None,
    agent_mode: str | None = None,
) -> str:
    """
    Build system prompt by reading markdown files from working directory.

    This function constructs the system prompt by loading markdown files from
    WORKING_DIR (~/.copaw by default). These files define the agent's behavior,
    personality, and operational guidelines.

    If the working directory prompt files are missing, CoPaw falls back to the
    packaged prompt assets under ``agents/md_files/<language>/`` so repo-side
    prompt updates can take effect without requiring a duplicated ~/.copaw copy.

    Loading order and priority:
    1. AGENTS.md (required) - Detailed workflows, rules, and guidelines
    2. SOUL.md (required) - Core identity and behavioral principles
    3. PROFILE.md (optional) - Agent identity and user profile

    Returns:
        str: Constructed system prompt from markdown files.
             If required files don't exist in either location, returns the
             default prompt.

    Example:
        If working_dir contains AGENTS.md, SOUL.md and PROFILE.md, they will be combined:
        "# AGENTS.md\\n\\n...\\n\\n# SOUL.md\\n\\n...\\n\\n# PROFILE.md\\n\\n..."
    """
    return _build_prompt_from_working_dir(
        file_order=PromptConfig.FILE_ORDER,
        default_prompt=DEFAULT_SYS_PROMPT,
        flight_mode=flight_mode,
        language=language,
        agent_mode=agent_mode,
    )


def build_safety_prompt_from_working_dir(flight_mode: bool = True) -> str:
    """Build dedicated safety prompt from SAFETY.md."""
    return _build_prompt_from_working_dir(
        file_order=SafetyPromptConfig.FILE_ORDER,
        default_prompt=DEFAULT_SAFETY_PROMPT,
        flight_mode=flight_mode,
    )


def build_planning_mode_prompt_from_working_dir(flight_mode: bool = True) -> str:
    """Build planning-only mode prompt from PLANNING.md."""
    return _load_prompt_file_from_working_dir(
        filename="PLANNING.md",
        default_prompt=DEFAULT_PLANNING_MODE_PROMPT,
        flight_mode=flight_mode,
    )


def build_planning_strict_format_prompt_from_working_dir(flight_mode: bool = True) -> str:
    """Build strict-format planning guidance from PLANNING_STRICT_FORMAT.md."""
    return _load_prompt_file_from_working_dir(
        filename="PLANNING_STRICT_FORMAT.md",
        default_prompt=DEFAULT_PLANNING_STRICT_FORMAT_PROMPT,
        flight_mode=flight_mode,
    )


def build_plan_review_prompt_from_working_dir(flight_mode: bool = True) -> str:
    """Build plan review prompt from PLAN_REVIEW.md."""
    return _load_prompt_file_from_working_dir(
        filename="PLAN_REVIEW.md",
        default_prompt=DEFAULT_PLAN_REVIEW_PROMPT,
        flight_mode=flight_mode,
    )


def build_followup_replanning_prompt_from_working_dir(flight_mode: bool = True) -> str:
    """Build follow-up replanning prompt from FOLLOWUP_REPLANNING.md."""
    return _load_prompt_file_from_working_dir(
        filename="FOLLOWUP_REPLANNING.md",
        default_prompt=DEFAULT_FOLLOWUP_REPLANNING_PROMPT,
        flight_mode=flight_mode,
    )


def build_safety_judge_prompt_from_working_dir(flight_mode: bool = True) -> str:
    """Build safety-judge output contract prompt from SAFETY_JUDGE.md."""
    return _load_prompt_file_from_working_dir(
        filename="SAFETY_JUDGE.md",
        default_prompt=DEFAULT_SAFETY_JUDGE_PROMPT,
        flight_mode=flight_mode,
    )


def build_bootstrap_guidance(
    language: str = "zh",
) -> str:
    """Build bootstrap guidance message for first-time setup.

    Args:
        language: Language code (en/zh)

    Returns:
        Formatted bootstrap guidance message
    """
    if language == "en":
        return """# 🌟 BOOTSTRAP MODE ACTIVATED

**IMPORTANT: You are in first-time setup mode.**

A `BOOTSTRAP.md` file exists in your working directory. This means you should guide the user through the bootstrap process to establish your identity and preferences.

**Your task:**
1. Read the BOOTSTRAP.md file, greet the user warmly as a first meeting, and guide them through the bootstrap process.
2. Follow the instructions in BOOTSTRAP.md. For example, help the user define your identity, their preferences, and establish the working relationship.
3. Create and update the necessary files (PROFILE.md, MEMORY.md, etc.) as described in the guide.
4. After completing the bootstrap process, delete BOOTSTRAP.md as instructed.

**If the user wants to skip:**
If the user explicitly says they want to skip the bootstrap or just want their question answered directly, then proceed to answer their original question below. You can always help them bootstrap later.

**Original user message:**
"""
    else:  # zh
        return """# 🌟 引导模式已激活

**重要：你正处于首次设置模式。**

你的工作目录中存在 `BOOTSTRAP.md` 文件。这意味着你应该引导用户完成引导流程，以建立你的身份和偏好。

**你的任务：**
1. 阅读 BOOTSTRAP.md 文件，友好地表示初次见面，引导用户完成引导流程。
2. 按照BOOTSTRAP.md 里面的指示执行。例如，帮助用户定义你的身份、他们的偏好，并建立工作关系
3. 按照指南中的描述创建和更新必要的文件（PROFILE.md、MEMORY.md 等）
4. 完成引导流程后，按照指示删除 BOOTSTRAP.md

**如果用户希望跳过：**
如果用户明确表示想跳过引导，那就继续回答下面的原始问题。你随时可以帮助他们完成引导。

**用户的原始消息：**
"""


__all__ = [
    "build_system_prompt_from_working_dir",
    "build_safety_prompt_from_working_dir",
    "build_planning_mode_prompt_from_working_dir",
    "build_planning_strict_format_prompt_from_working_dir",
    "build_plan_review_prompt_from_working_dir",
    "build_followup_replanning_prompt_from_working_dir",
    "build_safety_judge_prompt_from_working_dir",
    "build_bootstrap_guidance",
    "PromptBuilder",
    "PromptConfig",
    "SafetyPromptConfig",
    "DEFAULT_SYS_PROMPT",
    "DEFAULT_SAFETY_PROMPT",
    "DEFAULT_PLANNING_MODE_PROMPT",
    "DEFAULT_PLANNING_STRICT_FORMAT_PROMPT",
    "DEFAULT_PLAN_REVIEW_PROMPT",
    "DEFAULT_FOLLOWUP_REPLANNING_PROMPT",
    "DEFAULT_SAFETY_JUDGE_PROMPT",
    "SYS_PROMPT",  # Backward compatibility
    "SAFETY_PROMPT",
    "AgentMode",
    "normalize_agent_mode",
]
