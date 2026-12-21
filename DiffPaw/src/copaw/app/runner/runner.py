# -*- coding: utf-8 -*-
# pylint: disable=unused-argument too-many-branches too-many-statements
import asyncio
import json
import logging
import os
import re
from contextlib import suppress
from pathlib import Path
import hashlib

from agentscope.message import Msg, TextBlock, ThinkingBlock
from agentscope.pipeline import stream_printing_messages
from agentscope.tool import Toolkit
from agentscope_runtime.engine.runner import Runner
from agentscope_runtime.engine.schemas.agent_schemas import AgentRequest
from dotenv import load_dotenv

_PLANNING_TEXTS = {
    "zh": {
        "generating": "正在生成执行计划...",
        "revising": "正在根据修改意见重新规划执行计划...",
        "reviewing": "已生成计划草稿，正在复核动作与安全约束...",
        "decision_confirmed": "确认执行",
        "plan_dispatched": "计划已下发给 VLA 执行。FlyAgent 会根据状态回传自动勾选计划项。",
        "plan_dispatched_short": "计划已下发给 VLA 执行。FlyAgent会根据状态回传自动勾选计划项。",
        "decision_cancelled": "已取消计划",
        "plan_cancelled": "已取消这次执行计划。告诉我你想怎么改，我会重新规划。",
        "plan_failed_dispatch": "计划未能下发到 VLA。当前计划仍保留，你可以重试确认，或者取消后修改任务描述。",
        "no_pending_plan": "当前没有待确认的计划，请重新发起任务。",
        "pending_plan_changed": "当前待确认的计划已经变化，请基于最新计划重新确认。",
        "no_steps_generated": "当前计划没有生成可直接下发给 VLA 的步骤。请把任务改写成更明确、合规的飞行动作或观察任务后重试。",
        "pending_plan_exists": "当前有待确认的计划。请先在计划卡片中选择\"修改计划\"\"取消计划\"或\"确认执行\"。普通聊天输入不会自动修改当前计划。",
        "no_steps_in_revision": "这次修改没有生成可直接下发给 VLA 的步骤，原计划保持不变。请继续补充更明确、合规的执行要求。",
        "no_steps_in_new_plan": "当前需求没有生成可直接下发给 VLA 的步骤。请改写成更明确、合规的飞行动作或观察任务后重试。",
        "skipped_pending_plan": "已跳过待确认计划",
        "skipped_pending_plan_detail": "已跳过这次待确认计划，并按你的新指令继续处理。",
        "previous_question_prefix": "你的上一个问题是：",
        "no_previous_question": "我目前没有找到可用的上一条问题记录。",
        "cannot_determine_recent_location": "我目前无法确定\"刚刚的位置\"具体指哪里，请先说明你想回到哪个位置。",
        "no_recent_location_record": "我目前还没有可用的最近位置记录。",
        "recent_location_answer": "刚刚去过的地方是{phrase}。",
        "return_to_previous_location_title": "返回上一位置执行计划",
        "return_to_previous_location_goal": "返回刚刚去过的位置。",
        "return_to_previous_location_step": "返回上一位置",
    },
    "en": {
        "generating": "Generating execution plan...",
        "revising": "Revising execution plan based on feedback...",
        "reviewing": "Draft plan generated, reviewing actions and safety constraints...",
        "decision_confirmed": "Confirm Execution",
        "plan_dispatched": "Plan has been dispatched to VLA for execution. FlyAgent will automatically check off plan items based on status feedback.",
        "plan_dispatched_short": "Plan has been dispatched to VLA for execution. FlyAgent will automatically check off plan items based on status feedback.",
        "decision_cancelled": "Plan Cancelled",
        "plan_cancelled": "This execution plan has been cancelled. Tell me how you want to modify it, and I will replan.",
        "plan_failed_dispatch": "Failed to dispatch plan to VLA. The current plan is still retained. You can retry confirmation or cancel and modify the task description.",
        "no_pending_plan": "There is no pending plan to confirm. Please initiate a new task.",
        "pending_plan_changed": "The pending plan has changed. Please reconfirm based on the latest plan.",
        "no_steps_generated": "The current plan did not generate steps that can be directly dispatched to VLA. Please rewrite the task as more explicit and compliant flight actions or observation tasks.",
        "pending_plan_exists": "There is a pending plan awaiting confirmation. Please select 'Modify Plan', 'Cancel Plan', or 'Confirm Execution' in the plan card first. Regular chat input will not automatically modify the current plan.",
        "no_steps_in_revision": "This revision did not generate steps that can be directly dispatched to VLA. The original plan remains unchanged. Please provide more explicit and compliant execution requirements.",
        "no_steps_in_new_plan": "The current request did not generate steps that can be directly dispatched to VLA. Please rewrite it as more explicit and compliant flight actions or observation tasks.",
        "skipped_pending_plan": "Skipped Pending Plan",
        "skipped_pending_plan_detail": "The pending plan has been skipped, and I will proceed with your new instruction.",
        "previous_question_prefix": "Your previous question was: ",
        "no_previous_question": "I currently have no record of a previous question.",
        "cannot_determine_recent_location": "I cannot determine which 'recent location' you are referring to. Please specify which location you want to return to.",
        "no_recent_location_record": "I currently have no recent location record available.",
        "recent_location_answer": "The recent location was {phrase}.",
        "return_to_previous_location_title": "Return to Previous Location Plan",
        "return_to_previous_location_goal": "Return to the recent location.",
        "return_to_previous_location_step": "Return to Previous Location",
    }
}

from .command_dispatch import (
    _get_last_user_text,
    _is_command,
    run_command_path,
)
from .ephemeral_context import (
    strip_runtime_header_from_agent_memory,  # modify: 引入运行时上下文剥离函数，供会话保存前清洗用户消息
    strip_runtime_header_from_text,
)
from . import plan_mode_logging
from . import execution_flow_logging
from .query_error_dump import write_query_error_dump
from .session import SafeJSONSession
from .utils import build_env_context
from .planning import (
    DirectAnswerPlanningResponse,
    PLAN_APPROVAL_BLOCK_TYPE,
    ExecutionPlan,
    PendingPlan,
    PlanStep,
    UnsafePlanningRequestError,
    build_history_messages_for_plan_state,
    build_plan_approval_msg,
    build_runtime_text_message,
    create_pending_plan,
    extract_approval_decision,
    generate_execution_plan,
    is_plan_confirm_enabled,
    plan_approval_block_to_runtime_events,
)
from ..channels.schema import DEFAULT_CHANNEL
from ...flight import DEFAULT_FLIGHT_TASK_ID, FlightTaskStep
from ...agents.memory import MemoryManager
from ...agents.model_factory import create_model_and_formatter
from ...agents.modes import resolve_agent_mode, resolve_ui_mode
from ...agents.background_runner import (
    get_background_task_status,
    get_auto_loop_status,
    render_background_runner_result,
    start_auto_loop,
    start_background_task,
    stop_auto_loop,
    stop_background_task,
)
from ...agents.react_agent import CoPawAgent
from ...agents.skill_runtime import (
    inject_skill_runtime_into_msgs,
    inject_task_resume_into_msgs,
    parse_auto_command,
    parse_loop_command,
    parse_task_command,
    parse_skill_invocation,
    parse_resume_invocation,
    prepare_skill_runtime_context,
    prepare_task_resume_context,
    render_task_detail,
    render_task_list,
)
from ...agents.tools import read_file, write_file, edit_file
from ...agents.utils.token_counting import _get_token_counter
from ...config import load_config
from ...constant import (
    MEMORY_COMPACT_RATIO,
    WORKING_DIR,
)

logger = logging.getLogger(__name__)
_PLAN_HISTORY_MESSAGES_META_KEY = "plan_history_messages"
_RECENT_LOCATIONS_META_KEY = "recent_locations"
_LAST_RESOLVED_LOCATION_META_KEY = "last_resolved_location"
_RECENT_USER_QUERIES_META_KEY = "recent_user_queries"
_RUNTIME_LANGUAGE_META_KEY = "runtime_language"
_MAX_RECENT_USER_QUERIES = 10
_RETURN_TO_PREVIOUS_LOCATION_COMMAND = "Return to previous location"
_PLAN_APPROVAL_DEMO_MODE_ENV = "COPAW_PLAN_APPROVAL_DEMO_MODE"


def _is_truthy_env(name: str, default: str = "false") -> bool:
    raw = os.environ.get(name, default)
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


class AgentRunner(Runner):
    def __init__(self) -> None:
        super().__init__()
        self.framework_type = "agentscope"
        self._chat_manager = None  # Store chat_manager reference
        self._flight_service = None  # Flight task dispatcher
        self._mcp_manager = None  # MCP client manager for hot-reload
        self.memory_manager: MemoryManager | None = None
        self.out_type_converters = {
            PLAN_APPROVAL_BLOCK_TYPE: plan_approval_block_to_runtime_events,
        }

    def set_chat_manager(self, chat_manager):
        """Set chat manager for auto-registration.

        Args:
            chat_manager: ChatManager instance
        """
        self._chat_manager = chat_manager

    def set_flight_service(self, flight_service):
        """Set flight service for VLA task dispatch."""
        self._flight_service = flight_service

    def set_mcp_manager(self, mcp_manager):
        """Set MCP client manager for hot-reload support.

        Args:
            mcp_manager: MCPClientManager instance
        """
        self._mcp_manager = mcp_manager

    @staticmethod
    def _is_plan_approval_demo_mode_enabled() -> bool:
        return _is_truthy_env(_PLAN_APPROVAL_DEMO_MODE_ENV)

    @staticmethod
    def _derive_chat_name(msgs, language: str | None = "zh") -> str:
        """Build a stable chat title from the first user message."""
        if not msgs:
            return "New Chat"

        content = msgs[0].get_text_content()
        if not content:
            return "Media Message"

        clean_content = strip_runtime_header_from_text(content).strip()
        if clean_content:
            title_limit = 10 if AgentRunner._normalize_runtime_language(language) == "zh" else 20
            return clean_content[:title_limit]

        return "New Chat"

    @staticmethod
    def _normalize_runtime_language(language: str | None) -> str:
        normalized = str(language or "").strip().lower()
        return "zh" if normalized.startswith("zh") else "en"

    @classmethod
    def _remember_runtime_language(cls, chat, language: str | None) -> bool:
        if chat is None:
            return False

        normalized = cls._normalize_runtime_language(language)
        chat.meta = dict(chat.meta or {})
        if chat.meta.get(_RUNTIME_LANGUAGE_META_KEY) == normalized:
            return False
        chat.meta[_RUNTIME_LANGUAGE_META_KEY] = normalized
        return True

    async def query_handler(
        self,
        msgs,
        request: AgentRequest = None,
        **kwargs,
    ):
        """
        Handle agent query.
        """
        # Command path: do not create agent; yield from run_command_path
        query = _get_last_user_text(msgs)
        if query and _is_command(query):
            logger.info("Command path: %s", query.strip()[:50])
            async for msg, last in run_command_path(request, msgs, self):
                yield msg, last
            return

        agent = None
        chat = None
        session_state_loaded = False
        request_id = None
        error_occurred = False
        try:
            session_id = request.session_id
            user_id = request.user_id
            channel = getattr(request, "channel", DEFAULT_CHANNEL)
            language = getattr(request, "language", "zh")
            navigation_mode = getattr(request, "navigation_mode", "indoor")
            coding_mode_enabled = getattr(request, "coding_mode_enabled", False)

            # Set language in thread-local storage for tools to access
            import threading
            threading.current_thread().copaw_language = language

            # Log request start
            request_id = execution_flow_logging.log_request_start(
                session_id=session_id,
                user_id=user_id,
                channel=channel,
                user_query=query or "",
            )

            logger.info(
                "Handle agent query:\n%s",
                json.dumps(
                    {
                        "session_id": session_id,
                        "user_id": user_id,
                        "channel": channel,
                        "navigation_mode": navigation_mode,
                        "msgs_len": len(msgs) if msgs else 0,
                        "msgs_str": str(msgs)[:300] + "...",
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )

            env_context = build_env_context(
                session_id=session_id,
                user_id=user_id,
                channel=channel,
                working_dir=str(WORKING_DIR),
                language=language,
            )

            config = load_config()
            plan_channels = config.agents.running.plan_confirm_channels
            plan_max_steps = config.agents.running.plan_max_steps
            plan_review_enabled = getattr(
                config.agents.running,
                "plan_review_enabled",
                True,
            )

            name = self._derive_chat_name(msgs, language=language)

            if self._chat_manager is not None:
                chat = await self._chat_manager.get_or_create_chat(
                    session_id,
                    user_id,
                    channel,
                    name=name,
                )
            language_changed = self._remember_runtime_language(chat, language)
            if language_changed:
                await self._persist_chat_state(chat)
            if chat is not None and query:
                self._remember_user_query(chat, query)

            request_plan_confirm_override = (
                self._extract_request_plan_confirm_override(request)
            )
            if request_plan_confirm_override is not None:
                self._set_session_plan_confirm_override(
                    chat,
                    request_plan_confirm_override,
                )

            pending_plan = self._load_pending_plan(chat) # record whether there is a plan to be confirmed in the current chat
            approval = extract_approval_decision(request) # Has the front end sent a confirmation, cancellation, or modification of the plan card
            session_plan_confirm_override = (
                self._load_session_plan_confirm_override(chat)
            )
            if channel == "console":
                effective_plan_confirm_enabled = (
                    session_plan_confirm_override is True
                )
            else:
                effective_plan_confirm_enabled = (
                    session_plan_confirm_override
                    if session_plan_confirm_override is not None
                    else is_plan_confirm_enabled(
                        config.agents.running.interaction_mode,
                        plan_channels,
                        channel,
                    )
                )
            if (
                channel == "console"
                and query
                and self._is_plan_approval_demo_mode_enabled()
                and self._matches_direct_tool_query(query)
            ):
                effective_plan_confirm_enabled = True
            if coding_mode_enabled:
                effective_plan_confirm_enabled = False

            agent_mode = resolve_agent_mode(
                coding_mode_enabled=coding_mode_enabled,
                plan_confirm_enabled=effective_plan_confirm_enabled,
            )
            ui_mode = resolve_ui_mode(agent_mode)
            skill_runtime_context = None
            skill_runtime_invocation = None
            skill_runtime_error = None
            task_resume_context = None
            task_resume_invocation = None
            task_resume_error = None
            task_command = None
            auto_command = None
            loop_command = None
            if agent_mode == "coding":
                loop_command = parse_loop_command(query)
                auto_command = parse_auto_command(query)
                task_command = parse_task_command(query)
                task_resume_invocation = parse_resume_invocation(query)
                if loop_command is not None:
                    pass
                elif auto_command is not None:
                    pass
                elif task_command is not None:
                    pass
                elif task_resume_invocation is not None:
                    task_resume_context = prepare_task_resume_context(query)
                    if task_resume_context is None:
                        task_resume_error = "task_not_found"
                else:
                    skill_runtime_invocation = parse_skill_invocation(query)
                    skill_runtime_context = prepare_skill_runtime_context(
                        query,
                        session_id=session_id,
                        user_id=user_id,
                    )
                    if (
                        skill_runtime_invocation is not None
                        and skill_runtime_context is None
                    ):
                        skill_runtime_error = "skill_not_found"
            bypasses_planner = bool(
                query
                and effective_plan_confirm_enabled
                and self._should_bypass_plan_confirm_for_direct_tool(query)
            )
            route = (
                "planner"
                if effective_plan_confirm_enabled and not bypasses_planner
                else "agent"
            )
            if approval is not None:
                route = "pending_plan_approval"
            plan_mode_logging.write_agent_mode_route_log(
                ui_mode=ui_mode,
                agent_mode=agent_mode,
                route=route,
                session_id=session_id,
                user_query=query or "",
                channel=channel,
                plan_confirm_enabled=effective_plan_confirm_enabled,
                coding_mode_enabled=coding_mode_enabled,
                extra={
                    "navigation_mode": navigation_mode,
                    "pending_plan": pending_plan is not None,
                    "bypasses_planner": bypasses_planner,
                    "skill_runtime_task_id": (
                        skill_runtime_context.workspace.task_id
                        if skill_runtime_context is not None
                        else None
                    ),
                    "skill_runtime_skill": (
                        skill_runtime_invocation.skill_name
                        if skill_runtime_invocation is not None
                        else None
                    ),
                    "skill_runtime_error": skill_runtime_error,
                    "task_resume_task_id": (
                        task_resume_invocation.task_id
                        if task_resume_invocation is not None
                        else None
                    ),
                    "task_resume_error": task_resume_error,
                    "task_command": (
                        task_command.command
                        if task_command is not None
                        else None
                    ),
                    "task_command_task_id": (
                        task_command.task_id
                        if task_command is not None
                        else None
                    ),
                    "auto_command": (
                        auto_command.action
                        if auto_command is not None
                        else None
                    ),
                    "auto_command_task_id": (
                        auto_command.task_id
                        if auto_command is not None
                        else None
                    ),
                    "loop_command": (
                        loop_command.action
                        if loop_command is not None
                        else None
                    ),
                    "loop_command_task_id": (
                        loop_command.task_id
                        if loop_command is not None
                        else None
                    ),
                },
            )

            if loop_command is not None:
                if loop_command.action == "start":
                    result = await start_auto_loop(loop_command.task_id)
                elif loop_command.action == "stop":
                    result = await stop_auto_loop(loop_command.task_id)
                else:
                    result = get_auto_loop_status(loop_command.task_id)
                async for msg, last in self._stream_archived_text_message(
                    chat,
                    render_background_runner_result(result),
                    user_text=query,
                ):
                    yield msg, last
                return

            if auto_command is not None:
                if auto_command.action == "start":
                    result = await start_background_task(auto_command.task_id)
                elif auto_command.action == "stop":
                    result = await stop_background_task(auto_command.task_id)
                else:
                    result = get_background_task_status(auto_command.task_id)
                async for msg, last in self._stream_archived_text_message(
                    chat,
                    render_background_runner_result(result),
                    user_text=query,
                ):
                    yield msg, last
                return

            if task_command is not None:
                if task_command.command == "list":
                    text = render_task_list()
                elif task_command.task_id:
                    text = render_task_detail(task_command.task_id)
                else:
                    text = "任务命令格式不正确。"
                async for msg, last in self._stream_archived_text_message(
                    chat,
                    text,
                    user_text=query,
                ):
                    yield msg, last
                return

            if approval is not None and pending_plan is None:
                planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                async for msg, last in self._stream_archived_text_message(
                    chat,
                    planning_texts["no_pending_plan"],
                ):
                    yield msg, last
                return

            if approval is not None and pending_plan is not None:
                if approval.approval_request_id != pending_plan.approval_request_id:
                    logger.warning(
                        "Ignoring stale approval response: session=%s approval=%s pending=%s",
                        session_id,
                        approval.approval_request_id,
                        pending_plan.approval_request_id,
                    )
                    planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                    async for msg, last in self._stream_archived_text_message(
                        chat,
                        planning_texts["pending_plan_changed"],
                    ):
                        yield msg, last
                    return

                if approval.approve:
                    execution_flow_logging.log_plan_approval(
                        request_id=request_id,
                        approval_request_id=approval.approval_request_id,
                        approved=True,
                    )
                    if not pending_plan.plan.steps:
                        planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                        async for msg, last in self._stream_archived_text_message(
                            chat,
                            planning_texts["no_steps_generated"],
                        ):
                            yield msg, last
                        return
                    if chat is not None:
                        dispatched_to_vla = (
                            await self._dispatch_pending_plan_to_flight_service(
                                chat_id=chat.id,
                                pending_plan=pending_plan,
                                chat=chat,
                                request_id=request_id,
                                language=language,
                                navigation_mode=navigation_mode,
                            )
                        )
                        if dispatched_to_vla:
                            planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                            history_messages = build_history_messages_for_plan_state(
                                pending_plan,
                                approval_status="confirmed",
                                decision_text=planning_texts["decision_confirmed"],
                                result_text=planning_texts["plan_dispatched"],
                            )
                            self._append_plan_history_messages(
                                chat,
                                history_messages,
                            )
                            self._clear_pending_plan(chat)
                            if self._chat_manager is not None:
                                await self._chat_manager.update_chat(chat)
                            async for msg, last in self._stream_text_message_with_id(
                                planning_texts["plan_dispatched_short"],
                                message_id=(
                                    f"plan_result_{pending_plan.approval_request_id}"
                                ),
                            ):
                                yield msg, last
                            return
                    planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                    async for msg, last in self._stream_archived_text_message(
                        chat,
                        planning_texts["plan_failed_dispatch"],
                    ):
                        yield msg, last
                    return
                else:
                    execution_flow_logging.log_plan_approval(
                        request_id=request_id,
                        approval_request_id=approval.approval_request_id,
                        approved=False,
                        reason=approval.reason,
                    )
                    reason = (approval.reason or "").strip()
                    if not reason:
                        planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                        history_messages = build_history_messages_for_plan_state(
                            pending_plan,
                            approval_status="cancelled",
                            decision_text=planning_texts["decision_cancelled"],
                            result_text=planning_texts["plan_cancelled"],
                        )
                        self._append_plan_history_messages(
                            chat,
                            history_messages,
                        )
                        self._clear_pending_plan(chat)
                        if self._chat_manager is not None:
                            await self._chat_manager.update_chat(chat)
                        async for msg, last in self._stream_text_message_with_id(
                            planning_texts["plan_cancelled"],
                            message_id=(
                                f"plan_result_{pending_plan.approval_request_id}"
                            ),
                        ):
                            yield msg, last
                        return

                    revised_plan_task, revised_preview_queue = (
                        self._start_execution_plan_task(
                            user_query=pending_plan.original_user_query,
                            env_context=env_context,
                            max_steps=plan_max_steps,
                            review_enabled=plan_review_enabled,
                            previous_plan=pending_plan,
                            revision_feedback=reason,
                            language=language,
                            request_id=request_id,
                            navigation_mode=navigation_mode,
                            flight_mode=effective_plan_confirm_enabled,
                        )
                    )
                    planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                    async for msg, last in self._stream_execution_plan_preview(
                        revised_plan_task,
                        revised_preview_queue,
                        user_query=pending_plan.original_user_query,
                        initial_text=planning_texts["revising"],
                    ):
                        yield msg, last
                    try:
                        revised_plan = await revised_plan_task
                    except UnsafePlanningRequestError as exc:
                        async for msg, last in self._stream_archived_text_message(
                            chat,
                            exc.reason,
                            user_text=reason,
                        ):
                            yield msg, last
                        return
                    except DirectAnswerPlanningResponse as exc:
                        async for msg, last in self._stream_archived_text_message(
                            chat,
                            exc.answer,
                            user_text=reason,
                        ):
                            yield msg, last
                        return
                    if not revised_plan.steps:
                        planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                        async for msg, last in self._stream_archived_text_message(
                            chat,
                            planning_texts["no_steps_in_revision"],
                            user_text=reason,
                        ):
                            yield msg, last
                        return
                    pending_plan = create_pending_plan(
                        user_query=pending_plan.original_user_query,
                        channel=channel,
                        plan=revised_plan,
                        revision_feedback=reason,
                    )
                    self._set_pending_plan(chat, pending_plan)
                    await self._sync_pending_plan_navigation_preview(
                        chat,
                        pending_plan=pending_plan,
                        navigation_mode=navigation_mode,
                    )
                    await self._persist_chat_state(chat)
                    async for msg, last in self._stream_pending_plan(
                        pending_plan,
                        language,
                    ):
                        yield msg, last
                    return

            elif (
                pending_plan is not None
                and query
                and effective_plan_confirm_enabled
            ):
                if self._is_plan_approval_demo_mode_enabled():
                    planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                    history_messages = build_history_messages_for_plan_state(
                        pending_plan,
                        approval_status="cancelled",
                        decision_text=planning_texts["skipped_pending_plan"],
                        result_text=planning_texts["skipped_pending_plan_detail"],
                    )
                    self._append_plan_history_messages(
                        chat,
                        history_messages,
                    )
                    self._clear_pending_plan(chat)
                    await self._persist_chat_state(chat)
                else:
                    planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                    async for msg, last in self._stream_archived_text_message(
                        chat,
                        planning_texts["pending_plan_exists"],
                        user_text=query,
                    ):
                        yield msg, last
                    return

            elif pending_plan is not None and query:
                logger.info(
                    "Clearing pending plan before direct execution: session=%s channel=%s effective_plan_confirm=%s",
                    session_id,
                    channel,
                    effective_plan_confirm_enabled,
                )
                self._clear_pending_plan(chat)

            elif query and self._is_previous_question_query(query):
                previous_query = self._load_previous_user_query(chat, query)
                planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                response_text = (
                    f"{planning_texts['previous_question_prefix']}{previous_query}"
                    if previous_query
                    else planning_texts["no_previous_question"]
                )
                async for msg, last in self._stream_archived_text_message(
                    chat,
                    response_text,
                    user_text=query,
                ):
                    yield msg, last
                return

            if (
                query
                and effective_plan_confirm_enabled
                and self._should_bypass_plan_confirm_for_direct_tool(query)
            ):
                logger.info(
                    "Bypassing plan-confirm planner for direct observation/video query: %s",
                    query,
                )
 
            elif (
                query
                and effective_plan_confirm_enabled
                and not self._should_bypass_plan_confirm_for_direct_tool(query)
            ):
                asks_recent_location = self._is_recent_location_question(query)
                requests_recent_location = self._is_recent_location_action_request(
                    query,
                )
                if asks_recent_location or requests_recent_location:
                    snapshot = self._load_recent_location_snapshot(chat)
                    if snapshot is None:
                        planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                        fallback_text = (
                            planning_texts["cannot_determine_recent_location"]
                            if requests_recent_location
                            else planning_texts["no_recent_location_record"]
                        )
                        async for msg, last in self._stream_archived_text_message(
                            chat,
                            fallback_text,
                            user_text=query,
                        ):
                            yield msg, last
                        return

                    if asks_recent_location:
                        planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                        answer_text = self._build_recent_location_answer(snapshot, planning_texts)
                        async for msg, last in self._stream_archived_text_message(
                            chat,
                            answer_text,
                            user_text=(
                                query if not requests_recent_location else None
                            ),
                        ):
                            yield msg, last
                        if not requests_recent_location:
                            return

                    direct_plan = self._build_recent_location_plan(snapshot, language)
                    if direct_plan is not None:
                        pending_plan = create_pending_plan(
                            user_query=query,
                            channel=channel,
                            plan=direct_plan,
                        )
                        self._set_pending_plan(chat, pending_plan)
                        await self._sync_pending_plan_navigation_preview(
                            chat,
                            pending_plan=pending_plan,
                            navigation_mode=navigation_mode,
                        )
                        await self._persist_chat_state(chat)
                        async for msg, last in self._stream_pending_plan(
                            pending_plan,
                            language,
                        ):
                            yield msg, last
                        return

                execution_flow_logging.log_planning_start(
                    request_id=request_id,
                    user_query=query,
                )
                
                plan_task, preview_queue = self._start_execution_plan_task(
                    user_query=query,
                    env_context=env_context,
                    max_steps=plan_max_steps,
                    review_enabled=plan_review_enabled,
                    language=language,
                    request_id=request_id,
                    navigation_mode=navigation_mode,
                    flight_mode=effective_plan_confirm_enabled,
                )

                planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                async for msg, last in self._stream_execution_plan_preview(
                    plan_task,
                    preview_queue,
                    user_query=query,
                    initial_text=planning_texts["generating"],
                ):
                    yield msg, last
                try:
                    planned = await plan_task
                    execution_flow_logging.log_planning_end(
                        request_id=request_id,
                        plan_title=planned.title,
                        plan_goal=planned.goal,
                        steps_count=len(planned.steps),
                        language=language,
                    )
                except UnsafePlanningRequestError as exc:
                    async for msg, last in self._stream_archived_text_message(
                        chat,
                        exc.reason,
                        user_text=query,
                    ):
                        yield msg, last
                    return
                except DirectAnswerPlanningResponse as exc:
                    async for msg, last in self._stream_archived_text_message(
                        chat,
                        exc.answer,
                        user_text=query,
                    ):
                        yield msg, last
                    return
                if not planned.steps:
                    planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
                    async for msg, last in self._stream_archived_text_message(
                        chat,
                        planning_texts["no_steps_in_new_plan"],
                        user_text=query,
                    ):
                        yield msg, last
                    return
                pending_plan = create_pending_plan(
                    user_query=query,
                    channel=channel,
                    plan=planned,
                )
                self._set_pending_plan(chat, pending_plan)
                await self._sync_pending_plan_navigation_preview(
                    chat,
                    pending_plan=pending_plan,
                    navigation_mode=navigation_mode,
                )
                await self._persist_chat_state(chat)
                async for msg, last in self._stream_pending_plan(
                    pending_plan,
                    language,
                ):
                    yield msg, last
                return

            # Get MCP clients from manager (hot-reloadable)
            mcp_clients = []
            if self._mcp_manager is not None:
                mcp_clients = await self._mcp_manager.get_clients()

            max_iters = config.agents.running.max_iters
            max_input_length = config.agents.running.max_input_length

            agent = CoPawAgent(
                env_context=env_context,
                mcp_clients=mcp_clients,
                memory_manager=self.memory_manager,
                max_iters=max_iters,
                max_input_length=max_input_length,
                flight_mode=effective_plan_confirm_enabled,
                agent_mode=agent_mode,
                language=language,
            )
            await agent.register_mcp_clients()
            agent.set_console_output_enabled(enabled=False)

            logger.debug(
                f"Agent Query msgs {msgs}",
            )
            if task_resume_context is not None:
                agent_msgs = inject_task_resume_into_msgs(
                    msgs,
                    task_resume_context,
                )
            elif skill_runtime_context is not None:
                agent_msgs = inject_skill_runtime_into_msgs(
                    msgs,
                    skill_runtime_context,
                )
            else:
                agent_msgs = msgs

            try:
                await self.session.load_session_state(
                    session_id=session_id,
                    user_id=user_id,
                    agent=agent,
                )
            except KeyError as e:
                logger.warning(
                    "load_session_state skipped (state schema mismatch): %s; "
                    "will save fresh state on completion to recover file",
                    e,
                )
            session_state_loaded = True

            # Rebuild system prompt so it always reflects the latest
            # AGENTS.md / SOUL.md / PROFILE.md, not the stale one saved
            # in the session state.
            agent.rebuild_sys_prompt()

            plan_mode_logging.write_agent_prompt_log(
                mode=agent_mode,
                session_id=session_id,
                user_query=query or "",
                system_prompt=agent.sys_prompt or "",
                msgs=agent_msgs,
            )

            async for msg, last in stream_printing_messages(
                agents=[agent],
                coroutine_task=agent(agent_msgs),
            ):
                yield msg, last

        except asyncio.CancelledError:
            error_occurred = True
            logger.info(f"query_handler: {session_id} cancelled!")
            if request_id:
                execution_flow_logging.log_request_end(
                    request_id=request_id,
                    status="cancelled",
                )
            if agent is not None:
                await agent.interrupt()
            return
        except Exception as e:
            error_occurred = True
            if request_id:
                execution_flow_logging.log_request_end(
                    request_id=request_id,
                    status="failed",
                    error_message=str(e)[:500],
                )
            debug_dump_path = write_query_error_dump(
                request=request,
                exc=e,
                locals_=locals(),
            )
            path_hint = (
                f"\n(Details:  {debug_dump_path})" if debug_dump_path else ""
            )
            logger.exception(f"Error in query handler: {e}{path_hint}")
            if debug_dump_path:
                setattr(e, "debug_dump_path", debug_dump_path)
                if hasattr(e, "add_note"):
                    e.add_note(
                        f"(Details:  {debug_dump_path})",
                    )
                suffix = f"\n(Details:  {debug_dump_path})"
                e.args = (
                    (f"{e.args[0]}{suffix}" if e.args else suffix.strip()),
                ) + e.args[1:]
            raise
        finally:
            if not error_occurred and request_id:
                execution_flow_logging.log_request_end(
                    request_id=request_id,
                    status="success",
                )
            if agent is not None and session_state_loaded:
                # Runtime context prefix is for this turn only and should not
                # be persisted into long-term chat memory.
                strip_runtime_header_from_agent_memory(agent)  # modify: 在 save_session_state 前移除临时注入头，避免写入上下文历史
                await self.session.save_session_state(
                    session_id=session_id,
                    user_id=user_id,
                    agent=agent,
                )

            await self._persist_chat_state(chat)

    @staticmethod
    def _build_flight_step_string(step: PlanStep) -> str:
        command = (step.string or "").strip()
        if command:
            return command
        command = (step.resolved_string or "").strip()
        if command:
            return command
        title = step.title.strip()
        if title:
            return title
        return step.details.strip()

    @staticmethod
    def _is_return_to_previous_location_command(text: str) -> bool:
        normalized = re.sub(r"\s+", " ", (text or "").strip()).lower()
        return normalized == _RETURN_TO_PREVIOUS_LOCATION_COMMAND.lower()

    @classmethod
    def _resolve_flight_step_string(
        cls,
        step: PlanStep,
        *,
        chat=None,
    ) -> str:
        resolved = (step.resolved_string or "").strip()
        primary = (step.string or "").strip()
        if (
            cls._is_return_to_previous_location_command(resolved)
            or cls._is_return_to_previous_location_command(primary)
        ):
            return _RETURN_TO_PREVIOUS_LOCATION_COMMAND

        if resolved:
            return resolved
        if primary:
            return primary

        snapshot = cls._load_recent_location_snapshot(chat)
        if isinstance(snapshot, dict):
            command = str(snapshot.get("command") or "").strip()
            if command:
                return command
        return cls._build_flight_step_string(step)

    async def _dispatch_pending_plan_to_flight_service(
        self,
        *,
        chat_id: str,
        pending_plan: PendingPlan,
        chat=None,
        request_id: str = None,
        language: str = "zh",
        navigation_mode: str = "indoor",
    ) -> bool:
        if self._flight_service is None:
            return False

        steps = [
            FlightTaskStep(
                task_id=(
                    step.task_id
                    if step.task_id is not None
                    else DEFAULT_FLIGHT_TASK_ID
                ),
                title=step.title,
                string=self._resolve_flight_step_string(step, chat=chat),
                destination=str(getattr(step, "destination", "") or "").strip() or None,
                tool_name=step.tool_name,
                tool_input=dict(step.tool_input or {}),
                replan_instruction=step.replan_instruction,
            )
            for step in pending_plan.plan.steps
        ]
        if not steps:
            logger.warning(
                "Skipping VLA dispatch because pending plan has no steps: %s",
                pending_plan.approval_request_id,
            )
            return False

        # Log task dispatch for each step
        for step_index, step in enumerate(pending_plan.plan.steps, start=1):
            execution_flow_logging.log_task_dispatch(
                request_id=request_id or '',
                approval_request_id=pending_plan.approval_request_id,
                step_index=step_index,
                task_id=step.task_id if step.task_id is not None else DEFAULT_FLIGHT_TASK_ID,
                prompt=self._resolve_flight_step_string(step, chat=chat),
                title=step.title,
            )

        try:
            await self._flight_service.create_session(
                chat_id,
                plan_approval_request_id=pending_plan.approval_request_id,
                original_user_query=pending_plan.original_user_query,
                title=pending_plan.plan.title,
                goal=pending_plan.plan.goal,
                steps=steps,
                auto_advance=True,
                language=language,
                navigation_mode=navigation_mode,
            )
            await self._flight_service.approve_session(chat_id)
            return True
        except Exception:
            logger.exception(
                "Failed to dispatch approved plan to flight service: chat_id=%s approval_request_id=%s",
                chat_id,
                pending_plan.approval_request_id,
            )
            return False

    @staticmethod
    def _load_pending_plan(chat) -> PendingPlan | None:
        if chat is None or not isinstance(getattr(chat, "meta", None), dict):
            return None
        pending = chat.meta.get("pending_plan")
        if not pending:
            return None
        try:
            return PendingPlan.model_validate(pending)
        except Exception:
            logger.warning("Invalid pending_plan payload found in chat meta")
            return None

    @staticmethod
    def _set_pending_plan(chat, pending_plan: PendingPlan) -> None:
        if chat is None:
            return
        chat.meta = dict(chat.meta or {})
        chat.meta["pending_plan"] = pending_plan.model_dump(mode="json")

    async def _sync_pending_plan_navigation_preview(
        self,
        chat,
        *,
        pending_plan: PendingPlan,
        navigation_mode: str,
    ) -> None:
        if self._flight_service is None or chat is None:
            return
        chat_id = str(getattr(chat, "id", "") or "").strip()
        if not chat_id:
            return
        try:
            await self._flight_service.prepare_pending_plan_navigation_preview(
                chat_id=chat_id,
                pending_plan=pending_plan,
                navigation_mode=navigation_mode,
            )
        except Exception:
            logger.exception(
                "Failed to prepare pending plan navigation preview: chat_id=%s approval_request_id=%s",
                chat_id,
                pending_plan.approval_request_id,
            )

    def _clear_pending_plan(self, chat) -> None:
        if chat is None or not isinstance(getattr(chat, "meta", None), dict):
            return
        chat.meta.pop("pending_plan", None)
        if self._flight_service is not None:
            chat_id = str(getattr(chat, "id", "") or "").strip()
            if chat_id:
                self._flight_service.clear_pending_plan_navigation_preview(chat_id)

    @staticmethod
    def _append_plan_history_messages(chat, messages) -> None:
        if chat is None:
            return

        chat.meta = dict(chat.meta or {})
        existing = chat.meta.get(_PLAN_HISTORY_MESSAGES_META_KEY)
        history = existing if isinstance(existing, list) else []
        history.extend(message.model_dump(mode="json") for message in messages)
        chat.meta[_PLAN_HISTORY_MESSAGES_META_KEY] = history[-100:]

    async def _persist_chat_state(self, chat) -> None:
        if self._chat_manager is None or chat is None:
            return
        await self._chat_manager.update_chat(chat)

    async def _archive_runtime_text_messages(
        self,
        chat,
        *,
        user_text: str | None = None,
        assistant_text: str | None = None,
        assistant_message_id: str | None = None,
    ) -> None:
        history_messages = []
        clean_user_text = strip_runtime_header_from_text(user_text or "").strip()
        if clean_user_text:
            history_messages.append(
                build_runtime_text_message(clean_user_text, role="user"),
            )
        if assistant_text:
            history_messages.append(
                build_runtime_text_message(
                    assistant_text,
                    message_id=assistant_message_id,
                ),
            )
        if not history_messages:
            return
        self._append_plan_history_messages(chat, history_messages)
        await self._persist_chat_state(chat)

    async def _stream_archived_text_message(
        self,
        chat,
        text: str,
        *,
        user_text: str | None = None,
        message_id: str | None = None,
        last: bool = True,
    ):
        await self._archive_runtime_text_messages(
            chat,
            user_text=user_text,
            assistant_text=text,
            assistant_message_id=message_id,
        )
        if message_id:
            async for msg, current_last in self._stream_text_message_with_id(
                text,
                message_id=message_id,
                last=last,
            ):
                yield msg, current_last
            return

        async for msg, current_last in self._stream_text_message(
            text,
            last=last,
        ):
            yield msg, current_last

    @staticmethod
    def _load_session_plan_confirm_override(chat) -> bool | None:
        if chat is None or not isinstance(getattr(chat, "meta", None), dict):
            return None
        override = chat.meta.get("plan_confirm_enabled")
        return override if isinstance(override, bool) else None

    @staticmethod
    def _set_session_plan_confirm_override(chat, enabled: bool) -> None:
        if chat is None:
            return
        chat.meta = dict(chat.meta or {})
        chat.meta["plan_confirm_enabled"] = enabled

    @staticmethod
    def _extract_request_plan_confirm_override(
        request: AgentRequest | None,
    ) -> bool | None:
        if request is None:
            return None
        override = getattr(request, "plan_confirm_enabled", None)
        return override if isinstance(override, bool) else None

    @staticmethod
    def _remember_user_query(chat, query: str) -> None:
        clean_query = strip_runtime_header_from_text(query).strip()
        if not clean_query or chat is None:
            return
        chat.meta = dict(chat.meta or {})
        recent_queries = chat.meta.get(_RECENT_USER_QUERIES_META_KEY)
        history = (
            [item for item in recent_queries if isinstance(item, str) and item.strip()]
            if isinstance(recent_queries, list)
            else []
        )
        history.append(clean_query)
        chat.meta[_RECENT_USER_QUERIES_META_KEY] = history[-_MAX_RECENT_USER_QUERIES:]

    @staticmethod
    def _load_previous_user_query(chat, current_query: str) -> str | None:
        if chat is None or not isinstance(getattr(chat, "meta", None), dict):
            return None
        clean_current = strip_runtime_header_from_text(current_query).strip()
        recent_queries = chat.meta.get(_RECENT_USER_QUERIES_META_KEY)
        if not isinstance(recent_queries, list):
            return None

        history = [item.strip() for item in recent_queries if isinstance(item, str) and item.strip()]
        if not history:
            return None
        if clean_current and history and history[-1] == clean_current:
            history = history[:-1]
        return history[-1] if history else None

    @staticmethod
    def _is_previous_question_query(query: str) -> bool:
        clean_query = strip_runtime_header_from_text(query).strip().lower()
        return (
            "上一个问题" in clean_query
            or "上一条问题" in clean_query
            or "前一个问题" in clean_query
            or "previous question" in clean_query
        )
    
    @staticmethod
    def _contains_execution_intent(query: str) -> bool:
        clean_query = strip_runtime_header_from_text(query).strip().lower()
        markers = (
            "飞到",
            "飞过去",
            "前往",
            "导航",
            "返回",
            "回到",
            "进入",
            "移动",
            "旋转",
            "左转",
            "右转",
            "转向",
            "转过去",
            "回头看",
            "跟踪",
            "带我去",
            "探索",
            "起飞",
            "降落",
            "持续观察",
            "录制",
            "任务",
            "规划",
            "执行",
            "reach ",
            "return to ",
            "enter ",
            "search the ",
            "move ",
            "turn ",
        )
        if any(marker in clean_query for marker in markers):
            return True
        return bool(
            re.search(
                r"(?:左转|右转|转向|turn(?: to)?(?: the)? (?:left|right))\s*\d+(?:\.\d+)?\s*(?:度|degrees?)?",
                clean_query,
                re.IGNORECASE,
            )
        )

    @classmethod
    def _matches_direct_tool_query(cls, query: str) -> bool:
        clean_query = strip_runtime_header_from_text(query).strip().lower()
        if not clean_query:
            return False

        direct_camera_markers = (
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
            "发生了什么",
            "what's ahead",
            "the current scene",
            "the current camera",
            "take a look now",
            "help me take a look now",
            "what's there now",
            "are there any obstacles",
            "what is written on the sign",
            "what is written on the signboard",
            "is the door open",
            "is the window open",
            "what is being done now",
            "what happened"
        )
        if any(marker in clean_query for marker in direct_camera_markers):
            return not cls._contains_execution_intent(clean_query)

        direct_video_markers = (
            "总结这个视频",
            "分析这个视频",
            "视频里",
            "summarize this video",
            "analyze this video",
            "in the video",
        )
        if any(marker in clean_query for marker in direct_video_markers):
            return not any(
                marker in clean_query
                for marker in ("录制", "持续观察", "飞到", "前往", "导航", "capture", "recording", "record", "continuous observation", "fly to", "head for", "navigate")
            )

        return False

    @classmethod
    def _should_bypass_plan_confirm_for_direct_tool(cls, query: str) -> bool:
        if cls._is_plan_approval_demo_mode_enabled():
            return False
        return cls._matches_direct_tool_query(query)

    @staticmethod
    def _load_recent_location_snapshot(chat) -> dict | None:
        if chat is None or not isinstance(getattr(chat, "meta", None), dict):
            return None
        direct = chat.meta.get(_LAST_RESOLVED_LOCATION_META_KEY)
        if isinstance(direct, dict):
            return direct
        recent_locations = chat.meta.get(_RECENT_LOCATIONS_META_KEY)
        if not isinstance(recent_locations, list):
            return None
        for item in reversed(recent_locations):
            if isinstance(item, dict):
                return item
        return None

    @staticmethod
    def _contains_recent_location_reference(query: str) -> bool:
        clean_query = strip_runtime_header_from_text(query).strip().lower()
        markers = (
            "刚刚的位置",
            "刚才的位置",
            "刚刚去过的位置",
            "刚才去过的位置",
            "上一个位置",
            "上一位置",
            "那个位置",
            "那里",
            "previous location",
        )
        return any(marker in clean_query for marker in markers)

    @classmethod
    def _is_recent_location_question(cls, query: str) -> bool:
        clean_query = strip_runtime_header_from_text(query).strip().lower()
        if not cls._contains_recent_location_reference(clean_query):
            return False
        question_markers = (
            "是什么",
            "是哪里",
            "在哪",
            "哪儿",
            "哪里",
            "where",
            "what",
        )
        return any(marker in clean_query for marker in question_markers)

    @classmethod
    def _is_recent_location_action_request(cls, query: str) -> bool:
        clean_query = strip_runtime_header_from_text(query).strip().lower()
        if not cls._contains_recent_location_reference(clean_query):
            return False
        action_markers = (
            "回到",
            "返回",
            "回去",
            "再去",
            "前往",
            "go back",
            "return to",
        )
        return any(marker in clean_query for marker in action_markers)

    @staticmethod
    def _build_location_phrase(snapshot: dict | None) -> str | None:
        if not isinstance(snapshot, dict):
            return None
        for key in ("location_text", "title", "command"):
            value = snapshot.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None

    @classmethod
    def _build_recent_location_answer(cls, snapshot: dict, planning_texts: dict) -> str:
        phrase = cls._build_location_phrase(snapshot) or planning_texts.get("return_to_previous_location_step", "刚刚去过的位置")
        return planning_texts["recent_location_answer"].format(phrase=phrase)

    @classmethod
    def _build_recent_location_plan(cls, snapshot: dict, language: str = "zh") -> ExecutionPlan | None:
        command = str(snapshot.get("command") or "").strip()
        if not command:
            return None
        planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
        return ExecutionPlan(
            title=planning_texts["return_to_previous_location_title"],
            goal=planning_texts["return_to_previous_location_goal"],
            steps=[
                PlanStep(
                    title=planning_texts["return_to_previous_location_step"],
                    task_id=DEFAULT_FLIGHT_TASK_ID,
                    string=_RETURN_TO_PREVIOUS_LOCATION_COMMAND,
                    resolved_string=command,
                ),
            ],
            risks=[],
            requires_confirmation=True,
        )

    @staticmethod
    def _build_execution_msgs(
        pending_plan: PendingPlan,
        user_id: str,
    ) -> list[Msg]:
        plan_lines = [
            f"标题：{pending_plan.plan.title}",
            f"目标：{pending_plan.plan.goal}",
            "步骤：",
        ]
        for idx, step in enumerate(pending_plan.plan.steps, start=1):
            line = f"{idx}. {step.title}"
            if step.details:
                line += f"：{step.details}"
            plan_lines.append(line)

        if pending_plan.plan.risks:
            plan_lines.append("风险与注意事项：")
            plan_lines.extend(
                [f"- {risk}" for risk in pending_plan.plan.risks],
            )

        if pending_plan.last_revision_reason:
            plan_lines.append(
                f"最近一次修改意见：{pending_plan.last_revision_reason}",
            )

        plan_text = "\n".join(plan_lines)
        return [
            Msg(
                name="system",
                role="system",
                content=(
                    "用户已经确认了下面这份执行计划。"
                    "执行时应以该计划为主，但如果发现更安全或更合理的微调，"
                    "可以在明确说明后调整。\n\n"
                    f"{plan_text}"
                ),
            ),
            Msg(
                name=user_id or "user",
                role="user",
                content=pending_plan.original_user_query,
            ),
        ]

    @staticmethod
    async def _stream_text_message(text: str, *, last: bool = True):
        yield Msg(
            name="Friday",
            role="assistant",
            content=[TextBlock(type="text", text=text)],
        ), last

    @staticmethod
    async def _stream_text_message_with_id(
        text: str,
        *,
        message_id: str,
        last: bool = True,
    ):
        msg = Msg(
            name="Friday",
            role="assistant",
            content=[TextBlock(type="text", text=text)],
        )
        if message_id:
            msg.id = message_id
        yield msg, last

    @staticmethod
    def _build_reasoning_message_with_id(
        reasoning: str,
        *,
        message_id: str,
    ) -> Msg:
        msg = Msg(
            name="Friday",
            role="assistant",
            content=[ThinkingBlock(type="thinking", thinking=reasoning)],
        )
        if message_id:
            msg.id = message_id
        return msg

    @staticmethod
    def _start_execution_plan_task(
        *,
        user_query: str,
        env_context: str,
        max_steps: int,
        review_enabled: bool,
        previous_plan: PendingPlan | None = None,
        revision_feedback: str | None = None,
        language: str = "zh",
        request_id: str | None = None,
        navigation_mode: str = "indoor",
        flight_mode: bool = True,
    ) -> tuple[asyncio.Task[ExecutionPlan], asyncio.Queue[tuple[str, str]]]:
        preview_queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()

        async def _enqueue_preview(kind: str, text: str) -> None:
            await preview_queue.put((kind, text))

        planning_texts = _PLANNING_TEXTS.get(language, _PLANNING_TEXTS["zh"])
        task = asyncio.create_task(
            generate_execution_plan(
                user_query,
                env_context=env_context,
                max_steps=max_steps,
                review_enabled=review_enabled,
                previous_plan=previous_plan,
                revision_feedback=revision_feedback,
                preview_callback=_enqueue_preview,
                language=language,
                reviewing_text=planning_texts["reviewing"],
                request_id=request_id,
                navigation_mode=navigation_mode,
                flight_mode=flight_mode,
            )
        )
        return task, preview_queue

    @classmethod
    async def _stream_execution_plan_preview(
        cls,
        task: asyncio.Task[ExecutionPlan],
        preview_queue: asyncio.Queue[tuple[str, str]],
        *,
        user_query: str = "",
        initial_text: str,
    ):
        min_preview_growth = 16
        # Generate stable message IDs based on user query hash
        query_hash = hashlib.md5(user_query.encode('utf-8')).hexdigest()[:16]
        text_message_id = f"plan_preview_text_{query_hash}"
        reasoning_message_id = f"plan_preview_reasoning_{query_hash}"
        latest_text = ""
        latest_reasoning = ""
        emitted_text = ""
        emitted_reasoning = ""

        async def _flush_latest_reasoning(*, force: bool = False) -> Msg | None:
            nonlocal emitted_reasoning

            candidate = latest_reasoning.strip()
            if not candidate or candidate == emitted_reasoning:
                return None

            emitted_reasoning = candidate
            return cls._build_reasoning_message_with_id(
                candidate,
                message_id=reasoning_message_id,
            )

        def _stable_preview_snapshot(
            latest_value: str,
            emitted_value: str,
        ) -> str:
            stripped_value = latest_value.strip()
            if not stripped_value:
                return ""
            if stripped_value == emitted_value:
                return ""
            if stripped_value[-1] in "\n。！？!?；;，,：:":
                return stripped_value

            boundary_indexes = [
                stripped_value.rfind(marker)
                for marker in "\n。！？!?；;，,：:"
            ]
            stable_boundary = max(boundary_indexes)
            if stable_boundary < 0:
                return ""

            snapshot = stripped_value[: stable_boundary + 1].strip()
            if not snapshot or snapshot == emitted_value:
                return ""
            return snapshot

        def _select_increment_to_emit(
            latest_value: str,
            emitted_value: str,
        ) -> str:
            candidate_value = _stable_preview_snapshot(
                latest_value,
                emitted_value,
            )
            if not candidate_value:
                return ""
            if not emitted_value:
                return (
                    candidate_value
                    if len(candidate_value) >= min_preview_growth
                    else ""
                )
            if len(candidate_value) - len(emitted_value) < min_preview_growth:
                return ""
            return candidate_value

        while True:
            if task.done() and preview_queue.empty():
                break

            queue_task = asyncio.create_task(preview_queue.get())
            done, _ = await asyncio.wait(
                {task, queue_task},
                timeout=(
                    0.35
                    if not latest_text and not latest_reasoning
                    else 0.10
                ),
                return_when=asyncio.FIRST_COMPLETED,
            )

            if queue_task in done:
                kind, text = queue_task.result()
            else:
                queue_task.cancel()
                with suppress(asyncio.CancelledError):
                    await queue_task
                if task.done() and preview_queue.empty():
                    break
                if not latest_text and not latest_reasoning:
                    latest_text = initial_text
                    yield cls._build_text_message_with_id(
                        latest_text,
                        message_id=text_message_id,
                    ), False
                continue

            normalized_text = str(text or "").strip()
            if not normalized_text:
                continue

            if kind == "reasoning":
                if normalized_text == latest_reasoning:
                    continue
                latest_reasoning = normalized_text
                reasoning_message = await _flush_latest_reasoning()
                if reasoning_message is not None:
                    yield reasoning_message, False
                continue

            if kind == "reasoning_done":
                if latest_reasoning:
                    final_reasoning_msg = cls._build_reasoning_message_with_id(
                        latest_reasoning.strip(),
                        message_id=reasoning_message_id,
                    )
                    emitted_reasoning = latest_reasoning.strip()
                    yield final_reasoning_msg, True
                continue

            if kind in ("text", "status"):
                continue

            reasoning_message = await _flush_latest_reasoning(force=True)
            if reasoning_message is not None:
                yield reasoning_message, False
            if normalized_text == latest_text:
                continue
            latest_text = normalized_text
            emitted_text = latest_text
            yield cls._build_text_message_with_id(
                latest_text,
                message_id=text_message_id,
            ), False

        final_reasoning = latest_reasoning.strip()
        has_reasoning_output = bool(final_reasoning)

        task_exception = None
        if task.done():
            with suppress(asyncio.CancelledError):
                task_exception = task.exception()
        final_text = latest_text or emitted_text
        has_text_output = (
            final_text
            and not isinstance(task_exception, UnsafePlanningRequestError)
        )

        if has_reasoning_output:
            yield cls._build_reasoning_message_with_id(
                final_reasoning,
                message_id=reasoning_message_id,
            ), True

        if has_text_output:
            yield cls._build_text_message_with_id(
                final_text,
                message_id=text_message_id,
            ), True

    @staticmethod
    def _build_text_message_with_id(
        text: str,
        *,
        message_id: str,
    ) -> Msg:
        msg = Msg(
            name="Friday",
            role="assistant",
            content=[TextBlock(type="text", text=text)],
        )
        if message_id:
            msg.id = message_id
        return msg

    @staticmethod
    async def _stream_pending_plan(pending_plan: PendingPlan, language: str = "zh"):
        yield build_plan_approval_msg(pending_plan, language), True

    async def init_handler(self, *args, **kwargs):
        """
        Init handler.
        """
        # Load environment variables from .env file
        env_path = Path(__file__).resolve().parents[4] / ".env"
        if env_path.exists():
            load_dotenv(env_path)
            logger.debug(f"Loaded environment variables from {env_path}")
        else:
            logger.debug(
                f".env file not found at {env_path}, "
                "using existing environment variables",
            )

        session_dir = str(WORKING_DIR / "sessions")
        self.session = SafeJSONSession(save_dir=session_dir)

        try:
            if self.memory_manager is None:
                # Get config for memory manager
                config = load_config()
                max_input_length = config.agents.running.max_input_length

                # Create model and formatter
                chat_model, formatter = create_model_and_formatter()

                # Get token counter
                token_counter = _get_token_counter()

                # Create toolkit for memory manager
                toolkit = Toolkit()
                toolkit.register_tool_function(read_file)
                toolkit.register_tool_function(write_file)
                toolkit.register_tool_function(edit_file)

                # Initialize MemoryManager with new parameters
                self.memory_manager = MemoryManager(
                    working_dir=str(WORKING_DIR),
                    chat_model=chat_model,
                    formatter=formatter,
                    token_counter=token_counter,
                    toolkit=toolkit,
                    max_input_length=max_input_length,
                    memory_compact_ratio=MEMORY_COMPACT_RATIO,
                )
            await self.memory_manager.start()
        except Exception as e:
            logger.exception(f"MemoryManager start failed: {e}")

    async def shutdown_handler(self, *args, **kwargs):
        """
        Shutdown handler.
        """
        try:
            await self.memory_manager.close()
        except Exception as e:
            logger.warning(f"MemoryManager stop failed: {e}")
