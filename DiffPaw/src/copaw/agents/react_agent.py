# -*- coding: utf-8 -*-
"""CoPaw Agent - Main agent implementation.

This module provides the main CoPawAgent class built on ReActAgent,
with integrated tools, skills, and memory management.
"""
import asyncio
import logging
import os
from typing import Any, List, Literal, Optional, Type

from agentscope.agent import ReActAgent
from agentscope.mcp import HttpStatefulClient, StdIOStatefulClient
from agentscope.memory import InMemoryMemory
from agentscope.message import Msg
from agentscope.tool import Toolkit
from anyio import ClosedResourceError
from pydantic import BaseModel

from .command_handler import CommandHandler
from .hooks import BootstrapHook, MemoryCompactionHook
from .model_factory import create_model_and_formatter
from .prompt import build_system_prompt_from_working_dir, normalize_agent_mode
from .rag_context import build_memory_rag_context
from .skills_manager import (
    ensure_skills_initialized,
    get_working_skills_dir,
    list_available_skills,
)
from .tools import (
    amap_navigation,
    analyze_current_camera,
    analyze_current_camera_stream,
    browser_use,
    capture_ros_mission,
    capture_ros_mission_stream,
    desktop_screenshot,
    edit_file,
    execute_shell_command,
    get_current_time,
    get_weather,
    summary_video,
    summary_video_stream,
    vision_analyze,
    vision_analyze_stream,
    read_file,
    send_file_to_user,
    write_file,
    create_memory_search_tool,
    create_long_term_memory_search_tool,
    create_rag_answer_tool,
)
from .tools.amap_navigation import build_nav_input_from_text
from .utils import process_file_and_media_blocks_in_message
from ..agents.memory import MemoryManager
from ..config import load_config
from ..constant import (
    MEMORY_COMPACT_KEEP_RECENT,
    MEMORY_COMPACT_RATIO,
    WORKING_DIR,
)

logger = logging.getLogger(__name__)

# Valid namesake strategies for tool registration
NamesakeStrategy = Literal["override", "skip", "raise", "rename"]


def normalize_reasoning_tool_choice(
    tool_choice: Literal["auto", "none", "required"] | None,
    has_tools: bool,
) -> Literal["auto", "none", "required"] | None:
    """Normalize tool_choice for reasoning to reduce provider variance."""
    if tool_choice is None and has_tools:
        return "auto"
    return tool_choice


def _safe_env_int(key: str, default: int) -> int:
    value = os.getenv(key)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        logger.warning(
            "Invalid int env %s=%r, fallback to %s",
            key,
            value,
            default,
        )
        return default


def _safe_env_float(key: str, default: float) -> float:
    value = os.getenv(key)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        logger.warning(
            "Invalid float env %s=%r, fallback to %s",
            key,
            value,
            default,
        )
        return default


class CoPawAgent(ReActAgent):
    """CoPaw Agent with integrated tools, skills, and memory management.

    This agent extends ReActAgent with:
    - Built-in tools (shell, file operations, browser, etc.)
    - Dynamic skill loading from working directory
    - Memory management with auto-compaction
    - Bootstrap guidance for first-time setup
    - System command handling (/compact, /new, etc.)
    """

    @staticmethod
    def _is_plan_approval_demo_mode_enabled() -> bool:
        raw = os.environ.get("COPAW_PLAN_APPROVAL_DEMO_MODE", "false")
        return raw.strip().lower() in {"1", "true", "yes", "y", "on"}

    def __init__(
        self,
        env_context: Optional[str] = None,
        enable_memory_manager: bool = True,
        mcp_clients: Optional[List[Any]] = None,
        memory_manager: MemoryManager | None = None,
        max_iters: int = 50,
        max_input_length: int = 128 * 1024,  # 128K = 131072 tokens
        namesake_strategy: NamesakeStrategy = "skip",
        flight_mode: bool = True,
        agent_mode: str | None = None,
        language: str | None = None,
    ):
        """Initialize CoPawAgent.

        Args:
            env_context: Optional environment context to prepend to
                system prompt
            enable_memory_manager: Whether to enable memory manager
            mcp_clients: Optional list of MCP clients for tool
                integration
            memory_manager: Optional memory manager instance
            max_iters: Maximum number of reasoning-acting iterations
                (default: 50)
            max_input_length: Maximum input length in tokens for model
                context window (default: 128K = 131072)
            namesake_strategy: Strategy to handle namesake tool functions.
                Options: "override", "skip", "raise", "rename"
                (default: "skip")
        """
        self._env_context = env_context
        self._flight_mode = flight_mode
        self._agent_mode = normalize_agent_mode(
            agent_mode,
            flight_mode=flight_mode,
        )
        self._language = language
        self._max_input_length = max_input_length
        self._mcp_clients = mcp_clients or []
        self._namesake_strategy = namesake_strategy

        # Auto-RAG fallback:
        # Even if the model does not reliably call memory_search as a tool,
        # we can still retrieve memory and inject it temporarily.
        self._rag_auto_enabled = (
            os.getenv("COPAW_AUTO_RAG", "true").lower() != "false"
        )
        self._rag_max_results = max(
            1,
            _safe_env_int("COPAW_AUTO_RAG_MAX_RESULTS", 5),
        )
        self._rag_min_score = max(
            0.0,
            _safe_env_float("COPAW_AUTO_RAG_MIN_SCORE", 0.1),
        )
        self._rag_max_chars = max(
            512,
            _safe_env_int("COPAW_AUTO_RAG_MAX_CHARS", 4000),
        )

        # Memory compaction threshold: configurable ratio of max_input_length
        self._memory_compact_threshold = int(
            max_input_length * MEMORY_COMPACT_RATIO,
        )

        # Initialize toolkit with built-in tools
        toolkit = self._create_toolkit(namesake_strategy=namesake_strategy)

        # Load and register skills
        self._register_skills(toolkit)

        # Build system prompt
        sys_prompt = self._build_sys_prompt()

        # Create model and formatter using factory method
        model, formatter = create_model_and_formatter()

        # Initialize parent ReActAgent
        super().__init__(
            name="Friday",
            model=model,
            sys_prompt=sys_prompt,
            toolkit=toolkit,
            memory=InMemoryMemory(),
            formatter=formatter,
            max_iters=max_iters,
        )

        # Setup memory manager
        self._setup_memory_manager(
            enable_memory_manager,
            memory_manager,
            namesake_strategy,
        )

        # Setup command handler
        self.command_handler = CommandHandler(
            agent_name=self.name,
            memory=self.memory,
            memory_manager=self.memory_manager,
            enable_memory_manager=self._enable_memory_manager,
        )

        # Register hooks
        self._register_hooks()

    def _create_toolkit(
        self,
        namesake_strategy: NamesakeStrategy = "skip",
    ) -> Toolkit:
        """Create and populate toolkit with built-in tools.

        Args:
            namesake_strategy: Strategy to handle namesake tool functions.
                Options: "override", "skip", "raise", "rename"
                (default: "skip")

        Returns:
            Configured toolkit instance
        """
        toolkit = Toolkit()

        # Register built-in tools
        toolkit.register_tool_function(
            execute_shell_command,
            namesake_strategy=namesake_strategy,
        )
        toolkit.register_tool_function(
            read_file,
            namesake_strategy=namesake_strategy,
        )
        toolkit.register_tool_function(
            write_file,
            namesake_strategy=namesake_strategy,
        )
        toolkit.register_tool_function(
            edit_file,
            namesake_strategy=namesake_strategy,
        )
        toolkit.register_tool_function(
            browser_use,
            namesake_strategy=namesake_strategy,
        )
        toolkit.register_tool_function(
            desktop_screenshot,
            namesake_strategy=namesake_strategy,
        )
        toolkit.register_tool_function(
            send_file_to_user,
            namesake_strategy=namesake_strategy,
        )
        toolkit.register_tool_function(
            get_current_time,
            namesake_strategy=namesake_strategy,
        )
        toolkit.register_tool_function(
            get_weather,
            namesake_strategy=namesake_strategy,
        )
        toolkit.register_tool_function(
            amap_navigation,
            namesake_strategy=namesake_strategy,
        )
        # NOTE:
        # AgentScope will execute registered tool functions through a unified
        # streaming interface. In some runtime paths the framework directly
        # consumes the registered callable via `async for ... in tool(...)`.
        # Therefore we register the *_stream adapters here instead of the
        # plain coroutine implementations, while still keeping the original
        # `vision_analyze` / `summary_video` / ... functions awaitable for
        # internal direct calls and tests.
        toolkit.register_tool_function(
            vision_analyze_stream,
            func_name="vision_analyze",
            namesake_strategy=namesake_strategy,
        )
        toolkit.register_tool_function(
            analyze_current_camera_stream,
            func_name="analyze_current_camera",
            namesake_strategy=namesake_strategy,
        )
        toolkit.register_tool_function(
            summary_video_stream,
            func_name="summary_video",
            namesake_strategy=namesake_strategy,
        )
        toolkit.register_tool_function(
            capture_ros_mission_stream,
            func_name="capture_ros_mission",
            namesake_strategy=namesake_strategy,
        )
        toolkit.register_tool_function(
            create_rag_answer_tool(),
            namesake_strategy=namesake_strategy,
        )

        return toolkit

    def _register_skills(self, toolkit: Toolkit) -> None:
        """Load and register skills from working directory.

        Args:
            toolkit: Toolkit to register skills to
        """
        # Check skills initialization
        ensure_skills_initialized()

        working_skills_dir = get_working_skills_dir()
        available_skills = list_available_skills()

        for skill_name in available_skills:
            skill_dir = working_skills_dir / skill_name
            if skill_dir.exists():
                try:
                    toolkit.register_agent_skill(str(skill_dir))
                    logger.debug("Registered skill: %s", skill_name)
                except Exception as e:
                    logger.error(
                        "Failed to register skill '%s': %s",
                        skill_name,
                        e,
                    )

    def _build_sys_prompt(self) -> str:
        """Build system prompt from working dir files and env context.

        Returns:
            Complete system prompt string
        """
        sys_prompt = build_system_prompt_from_working_dir(
            flight_mode=self._flight_mode,
            agent_mode=self._agent_mode,
            language=self._language,
        )
        if self._env_context is not None:
            sys_prompt = self._env_context + "\n\n" + sys_prompt
        return sys_prompt

    def _setup_memory_manager(
        self,
        enable_memory_manager: bool,
        memory_manager: MemoryManager | None,
        namesake_strategy: NamesakeStrategy,
    ) -> None:
        """Setup memory manager and register memory search tool if enabled.

        Args:
            enable_memory_manager: Whether to enable memory manager
            memory_manager: Optional memory manager instance
            namesake_strategy: Strategy to handle namesake tool functions
        """
        # Check env var: if ENABLE_MEMORY_MANAGER=false, disable memory manager
        env_enable_mm = os.getenv("ENABLE_MEMORY_MANAGER", "")
        if env_enable_mm.lower() == "false":
            enable_memory_manager = False

        self._enable_memory_manager: bool = enable_memory_manager
        self.memory_manager = memory_manager

        # Register memory_search tool if enabled and available
        if self._enable_memory_manager and self.memory_manager is not None:
            # update memory manager
            self.memory_manager.chat_model = self.model
            self.memory_manager.formatter = self.formatter
            memory_toolkit = Toolkit()
            memory_toolkit.register_tool_function(
                read_file,
                namesake_strategy=self._namesake_strategy,
            )
            memory_toolkit.register_tool_function(
                write_file,
                namesake_strategy=self._namesake_strategy,
            )
            memory_toolkit.register_tool_function(
                edit_file,
                namesake_strategy=self._namesake_strategy,
            )
            self.memory_manager.toolkit = memory_toolkit
            self.memory_manager.update_config_params()

            self.memory = self.memory_manager.get_in_memory_memory()

            # Preferred agent-facing name:
            # explicit long-term-memory search, not generic "memory_search".
            self.toolkit.register_tool_function(
                create_long_term_memory_search_tool(self.memory_manager),
                namesake_strategy=namesake_strategy,
            )
            logger.debug("Registered search_long_term_memory tool")

            # Optional backward-compat alias, disabled by default.
            if os.getenv(
                "COPAW_REGISTER_LEGACY_MEMORY_SEARCH",
                "false",
            ).lower() == "true":
                self.toolkit.register_tool_function(
                    create_memory_search_tool(self.memory_manager),
                    namesake_strategy=namesake_strategy,
                )
                logger.debug("Registered legacy memory_search tool")

    def _register_hooks(self) -> None:
        """Register pre-reasoning hooks for bootstrap and memory compaction."""
        # Bootstrap hook - checks BOOTSTRAP.md on first interaction
        config = load_config()
        bootstrap_hook = BootstrapHook(
            working_dir=WORKING_DIR,
            language=config.agents.language,
        )
        self.register_instance_hook(
            hook_type="pre_reasoning",
            hook_name="bootstrap_hook",
            hook=bootstrap_hook.__call__,
        )
        logger.debug("Registered bootstrap hook")

        # Memory compaction hook - auto-compact when context is full
        if self._enable_memory_manager and self.memory_manager is not None:
            memory_compact_hook = MemoryCompactionHook(
                memory_manager=self.memory_manager,
                memory_compact_threshold=self._memory_compact_threshold,
                keep_recent=MEMORY_COMPACT_KEEP_RECENT,
            )
            self.register_instance_hook(
                hook_type="pre_reasoning",
                hook_name="memory_compact_hook",
                hook=memory_compact_hook.__call__,
            )
            logger.debug("Registered memory compaction hook")

    def _sync_system_prompt_to_memory(self) -> None:
        """Sync current system prompt into the first system message in memory."""
        for msg, _marks in self.memory.content:
            if getattr(msg, "role", None) == "system":
                msg.content = self.sys_prompt
                break

    def rebuild_sys_prompt(self) -> None:
        """Rebuild and replace the system prompt.

        Useful after load_session_state to ensure the prompt reflects
        the latest AGENTS.md / SOUL.md / PROFILE.md on disk.

        Updates both self._sys_prompt and the first system-role
        message stored in self.memory.content (if one exists).
        """
        self._sys_prompt = self._build_sys_prompt()
        self._sync_system_prompt_to_memory()

    async def _build_auto_rag_text(self, query: str | None) -> str | None:
        """Build temporary RAG text for the current user query."""
        if not self._rag_auto_enabled:
            return None
        if not self._enable_memory_manager or self.memory_manager is None:
            return None

        return await build_memory_rag_context(
            self.memory_manager,
            query or "",
            max_results=self._rag_max_results,
            min_score=self._rag_min_score,
            max_chars=self._rag_max_chars,
        )

    def _apply_temporary_rag_context(self, rag_text: str) -> str:
        """Temporarily append RAG context to system prompt for one turn."""
        original_sys_prompt = self.sys_prompt
        self._sys_prompt = (
            f"{original_sys_prompt}\n\n"
            "### Auto-RAG Context For Current User Message\n"
            "Use the following retrieved context only when it is directly "
            "relevant to the latest user request. If it conflicts with the "
            "latest user message, follow the latest user message.\n\n"
            f"{rag_text}"
        )
        self._sync_system_prompt_to_memory()
        return original_sys_prompt

    def _restore_system_prompt(self, original_sys_prompt: str) -> None:
        """Restore the original system prompt after one temporary turn."""
        self._sys_prompt = original_sys_prompt
        self._sync_system_prompt_to_memory()

    async def register_mcp_clients(
        self,
        namesake_strategy: NamesakeStrategy = "skip",
    ) -> None:
        """Register MCP clients on this agent's toolkit after construction.

        Args:
            namesake_strategy: Strategy to handle namesake tool functions.
                Options: "override", "skip", "raise", "rename"
                (default: "skip")
        """
        for i, client in enumerate(self._mcp_clients):
            client_name = getattr(client, "name", repr(client))
            try:
                await self.toolkit.register_mcp_client(
                    client,
                    namesake_strategy=namesake_strategy,
                )
            except (ClosedResourceError, asyncio.CancelledError) as error:
                if self._should_propagate_cancelled_error(error):
                    raise
                logger.warning(
                    "MCP client '%s' session interrupted while listing tools; "
                    "trying recovery",
                    client_name,
                )
                recovered_client = await self._recover_mcp_client(client)
                if recovered_client is not None:
                    self._mcp_clients[i] = recovered_client
                    try:
                        await self.toolkit.register_mcp_client(
                            recovered_client,
                            namesake_strategy=namesake_strategy,
                        )
                        continue
                    except asyncio.CancelledError as recover_error:
                        if self._should_propagate_cancelled_error(
                            recover_error,
                        ):
                            raise
                        logger.warning(
                            "MCP client '%s' registration cancelled after "
                            "recovery, skipping",
                            client_name,
                        )
                    except Exception as e:  # pylint: disable=broad-except
                        logger.warning(
                            "MCP client '%s' still unavailable after "
                            "recovery, skipping: %s",
                            client_name,
                            e,
                        )
                else:
                    logger.warning(
                        "MCP client '%s' recovery failed, skipping",
                        client_name,
                    )
            except Exception as e:  # pylint: disable=broad-except
                logger.exception(
                    "Unexpected error registering MCP client '%s': %s",
                    client_name,
                    e,
                )
                raise

    async def _recover_mcp_client(self, client: Any) -> Any | None:
        """Recover MCP client from broken session and return healthy client."""
        if await self._reconnect_mcp_client(client):
            return client

        rebuilt_client = self._rebuild_mcp_client(client)
        if rebuilt_client is None:
            return None

        if await self._reconnect_mcp_client(rebuilt_client):
            return self._reuse_shared_client_reference(
                original_client=client,
                rebuilt_client=rebuilt_client,
            )

        return None

    @staticmethod
    def _reuse_shared_client_reference(
        original_client: Any,
        rebuilt_client: Any,
    ) -> Any:
        """Keep manager-shared client reference stable after rebuild."""
        original_dict = getattr(original_client, "__dict__", None)
        rebuilt_dict = getattr(rebuilt_client, "__dict__", None)
        if isinstance(original_dict, dict) and isinstance(rebuilt_dict, dict):
            original_dict.update(rebuilt_dict)
            return original_client
        return rebuilt_client

    @staticmethod
    def _should_propagate_cancelled_error(error: BaseException) -> bool:
        """Only swallow MCP-internal cancellations, not task cancellation."""
        if not isinstance(error, asyncio.CancelledError):
            return False

        task = asyncio.current_task()
        if task is None:
            return False

        cancelling = getattr(task, "cancelling", None)
        if callable(cancelling):
            return cancelling() > 0

        # Python < 3.11: Task.cancelling() is unavailable.
        # Fall back to propagating CancelledError to avoid swallowing
        # genuine task cancellations when we cannot inspect the state.
        return True

    @staticmethod
    async def _reconnect_mcp_client(
        client: Any,
        timeout: float = 60.0,
    ) -> bool:
        """Best-effort reconnect for stateful MCP clients."""
        close_fn = getattr(client, "close", None)
        if callable(close_fn):
            try:
                await close_fn()
            except asyncio.CancelledError:
                raise
            except Exception:  # pylint: disable=broad-except
                pass

        connect_fn = getattr(client, "connect", None)
        if not callable(connect_fn):
            return False

        try:
            await asyncio.wait_for(connect_fn(), timeout=timeout)
            return True
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            return False
        except Exception:  # pylint: disable=broad-except
            return False

    @staticmethod
    def _rebuild_mcp_client(client: Any) -> Any | None:
        """Rebuild a fresh MCP client instance from stored config metadata."""
        rebuild_info = getattr(client, "_copaw_rebuild_info", None)
        if not isinstance(rebuild_info, dict):
            return None

        transport = rebuild_info.get("transport")
        name = rebuild_info.get("name")

        try:
            if transport == "stdio":
                rebuilt_client = StdIOStatefulClient(
                    name=name,
                    command=rebuild_info.get("command"),
                    args=rebuild_info.get("args", []),
                    env=rebuild_info.get("env", {}),
                    cwd=rebuild_info.get("cwd"),
                )
                setattr(rebuilt_client, "_copaw_rebuild_info", rebuild_info)
                return rebuilt_client

            rebuilt_client = HttpStatefulClient(
                name=name,
                transport=transport,
                url=rebuild_info.get("url"),
                headers=rebuild_info.get("headers"),
            )
            setattr(rebuilt_client, "_copaw_rebuild_info", rebuild_info)
            return rebuilt_client
        except Exception:  # pylint: disable=broad-except
            return None

    async def _reasoning(
        self,
        tool_choice: Literal["auto", "none", "required"] | None = None,
    ) -> Msg:
        """Ensure a stable default tool-choice behavior across providers."""
        tool_choice = normalize_reasoning_tool_choice(
            tool_choice=tool_choice,
            has_tools=bool(self.toolkit.get_json_schemas()),
        )

        logger.info(
            "Calling _reasoning with tool_choice=%s, has_tools=%s",
            tool_choice,
            bool(self.toolkit.get_json_schemas()),
        )

        msg_reasoning = await super()._reasoning(tool_choice=tool_choice)

        if msg_reasoning is None:
            logger.error(
                "super()._reasoning returned None. "
                "This usually means model/provider tool-calling output is incompatible."
            )
            raise RuntimeError(
                "Model reasoning returned None. "
                "Please check provider/model formatter compatibility."
            )

        return msg_reasoning


    @staticmethod
    def _should_prefer_doc_rag(query: str | None) -> bool:
        if not query:
            return False

        q = query.lower()

        keywords = [
            "use rag",
            "根据文档",
            "文档里",
            "文档中",
            "手册里",
            "手册中",
        ]
        return any(k in q for k in keywords)

    @staticmethod
    def _should_force_current_camera_analysis(query: str | None) -> bool:
        if not query:
            return False

        q = query.lower()
        camera_markers = (
            "前面有什么",
            "当前画面",
            "当前相机",
            "看一下现在",
            "帮我看看现在",
            "现在有什么",
            "有没有障碍物",
            "牌子写了什么",
            "标牌写了什么",
            "门开着吗",
            "窗开着吗",
            "现在在干什么",
            "what's in front",
            "current camera",
            "current frame",
        )
        execution_markers = (
            "飞到",
            "前往",
            "导航",
            "返回",
            "进入",
            "移动",
            "旋转",
            "跟踪",
            "持续",
            "观察",
            "录制",
            "视频",
            "mission",
            "任务",
            "规划",
        )

        if any(marker in q for marker in execution_markers):
            return False
        return any(marker in q for marker in camera_markers)  

    async def _reply_with_navigation_tool(
        self,
        msg: Msg | list[Msg] | None,
        query: str | None,
    ) -> Msg:
        tool_input = query or ""
        if isinstance(tool_input, str) and tool_input.strip():
            try:
                tool_input = build_nav_input_from_text(tool_input)
            except Exception as exc:  # pylint: disable=broad-except
                logger.debug(
                    "Navigation NL parse failed, fallback to raw query: %s",
                    exc,
                )
        if msg is not None:
            await self.memory.add(msg)
        try:
            tool_res = await amap_navigation(tool_input)
            reply_msg = Msg(
                name=self.name,
                role="assistant",
                content=tool_res.content,
            )
        except Exception as exc:  # pylint: disable=broad-except
            logger.exception("Forced navigation tool call failed: %s", exc)
            reply_msg = Msg(
                name=self.name,
                role="assistant",
                content=[{"type": "text", "text": f"导航工具调用失败：{exc}"}],
            )
        await self.memory.add(reply_msg)
        await self.print(reply_msg, True)
        return reply_msg

    async def _reply_with_current_camera_tool(
        self,
        msg: Msg | list[Msg] | None,
        query: str | None,
    ) -> Msg:
        tool_input = query or ""
        if msg is not None:
            await self.memory.add(msg)

        try:
            tool_res = await vision_analyze(
                source="current_camera",
                summary_instruction=(
                    "请直接回答用户问题。"
                    "只基于当前无人机相机画面中直接可见的信息；"
                    "如果无法确认，请明确说明。\n"
                    f"用户问题：{tool_input}"
                ),
            )
            reply_msg = Msg(
                name=self.name,
                role="assistant",
                content=tool_res.content,
            )
        except Exception as exc:  # pylint: disable=broad-except
            logger.exception("Forced current-camera tool call failed: %s", exc)
            reply_msg = Msg(
                name=self.name,
                role="assistant",
                content=[
                    {
                        "type": "text",
                        "text": f"当前相机分析工具调用失败：{exc}",
                    }
                ],
            )

        await self.memory.add(reply_msg)
        await self.print(reply_msg, True)
        return reply_msg

    async def reply(
        self,
        msg: Msg | list[Msg] | None = None,
        structured_model: Type[BaseModel] | None = None,
    ) -> Msg:
        """Override reply to process file blocks, handle commands, and inject RAG hints."""
        if msg is not None:
            await process_file_and_media_blocks_in_message(msg)

        last_msg = msg[-1] if isinstance(msg, list) else msg
        query = (
            last_msg.get_text_content() if isinstance(last_msg, Msg) else None
        )

        if self.command_handler.is_command(query):
            logger.info("Received command: %s", query)
            cmd_msg = await self.command_handler.handle_command(query)
            await self.print(cmd_msg)
            return cmd_msg

        if (
            not self._is_plan_approval_demo_mode_enabled()
            and self._should_force_current_camera_analysis(query)
        ):
            logger.info("Forced current-camera analysis for query: %s", query)
            return await self._reply_with_current_camera_tool(msg, query)

        if self._should_prefer_doc_rag(query):
            routing_hint = Msg(
                name="system",
                role="system",
                content=[
                    {
                        "type": "text",
                        "text": (
                            "This question is about project documentation. "
                            "Prefer using the `rag_answer` tool first. "
                            "`search_long_term_memory` is only for MEMORY.md and memory notes."
                        ),
                    }
                ],
            )

            # FIX 1: add() is async, must await
            await self.memory.add(routing_hint)
            logger.info("Injected routing hint for doc-RAG query: %s", query)

        try:
            reply_msg = await super().reply(
                msg=msg,
                structured_model=structured_model,
            )
        except Exception:
            logger.exception("super().reply failed for query=%r", query)
            raise

        if reply_msg is None:
            logger.error("super().reply returned None for query=%r", query)
            return Msg(
                name=self.name,
                role="assistant",
                content="Agent internal error: super().reply returned None.",
            )

        return reply_msg

    async def interrupt(self, msg: Msg | list[Msg] | None = None) -> None:
        """Interrupt the current reply process and wait for cleanup."""
        if self._reply_task and not self._reply_task.done():
            task = self._reply_task
            task.cancel(msg)
            try:
                await task
            except asyncio.CancelledError:
                if not task.cancelled():
                    raise
            except Exception:
                logger.warning(
                    "Exception occurred during interrupt cleanup",
                    exc_info=True,
                )
