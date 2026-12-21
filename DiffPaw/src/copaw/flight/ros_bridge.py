# -*- coding: utf-8 -*-
"""ROS topic adapter for CoPaw flight orchestration."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
import threading
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Callable

from .models import FlightStatusEvent, FlightTaskEnvelope, FlightTaskLogEntry
from .vln_tools import DIFF_VLN_TOOL_SCHEMA, classify_vln_outcome

logger = logging.getLogger(__name__)


def _beijing_now_iso() -> str:
    """Return an ISO8601 Beijing timestamp (UTC+8)."""
    return datetime.now(timezone(timedelta(hours=8))).isoformat()


def _bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _default_rostopic_publish_log_path() -> Path:
    """Default NDJSON path for outbound VlnRequest payloads (repo data/logs)."""
    repo_root = Path(__file__).resolve().parents[3]
    return repo_root / "data" / "logs" / "rostopic_publish.jsonl"


def _serialize_ros_stamp(stamp) -> object | None:
    """JSON-friendly header.stamp (ROS1 Time or test doubles)."""
    if stamp is None:
        return None
    secs = getattr(stamp, "secs", None)
    nsecs = getattr(stamp, "nsecs", None)
    if secs is not None and nsecs is not None:
        return {"secs": int(secs), "nsecs": int(nsecs)}
    return str(stamp)


class FlightRosBridge:
    """Publish Diff-VLN tool-use VlnRequests and normalize VLN status events."""

    def __init__(
        self,
        on_status_event: Callable[[FlightStatusEvent], None],
    ) -> None:
        self.task_topic = os.environ.get(
            "COPAW_FLIGHT_TASK_TOPIC",
            "/vln/input/request",
        )
        self.vln_task_outcome_topic = os.environ.get(
            "COPAW_VLN_TASK_OUTCOME_TOPIC",
            "/monitor/task_outcome",
        )
        self.vln_command_status_topic = os.environ.get(
            "COPAW_VLN_COMMAND_STATUS_TOPIC",
            "/monitor/command_status",
        )
        self.agent_log_topic = os.environ.get(
            "COPAW_FLIGHT_AGENT_LOG_TOPIC",
            "/agent_run/log",
        )
        self.node_name = os.environ.get(
            "COPAW_FLIGHT_ROS_NODE_NAME",
            "copaw_flight_bridge",
        )

        self._agent_prompt_log_enabled = _bool_env(
            "COPAW_AGENT_PROMPT_LOG_ENABLED",
            True,
        )
        _agent_prompt_log_file = os.environ.get(
            "COPAW_AGENT_PROMPT_LOG_FILE",
            "",
        ).strip()
        self._agent_prompt_log_path = (
            Path(_agent_prompt_log_file).expanduser().resolve()
            if _agent_prompt_log_file
            else _default_rostopic_publish_log_path()
        )
        self._agent_prompt_log_lock = threading.Lock()

        self._on_status_event = on_status_event
        self._rospy = None
        self._task_msg_cls = None
        self._publisher = None
        self._outcome_subscriber = None
        self._command_status_subscriber = None
        self._agent_log_subscriber = None
        self._enabled = False
        self._publish_seq = 0
        self._state_lock = threading.Lock()
        self._active_envelope: FlightTaskEnvelope | None = None
        self._active_seen_running = False
        self._init_lock = threading.Lock()
        self._init_failed = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ros_bridge_init")

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _sync_start(self) -> None:
        with self._init_lock:
            if self._enabled or self._init_failed:
                return

            try:
                import rospy  # type: ignore
                from quadrotor_msgs.msg import VlnRequest  # type: ignore
                from std_msgs.msg import Int32, String  # type: ignore
            except ModuleNotFoundError as exc:
                logger.warning(
                    "Flight ROS bridge disabled because ROS Python dependencies are missing: %s",
                    exc,
                )
                self._init_failed = True
                return
            except Exception:
                logger.exception(
                    "Flight ROS bridge disabled because ROS modules failed to import"
                )
                self._init_failed = True
                return

            self._rospy = rospy
            self._task_msg_cls = VlnRequest

            try:
                if not rospy.core.is_initialized():
                    rospy.init_node(
                        self.node_name,
                        anonymous=True,
                        disable_signals=True,
                    )

                self._publisher = rospy.Publisher(
                    self.task_topic,
                    VlnRequest,
                    queue_size=10,
                )
                self._outcome_subscriber = rospy.Subscriber(
                    self.vln_task_outcome_topic,
                    String,
                    self._vln_task_outcome_callback,
                    queue_size=50,
                )
                self._command_status_subscriber = rospy.Subscriber(
                    self.vln_command_status_topic,
                    Int32,
                    self._vln_command_status_callback,
                    queue_size=50,
                )
                self._agent_log_subscriber = rospy.Subscriber(
                    self.agent_log_topic,
                    String,
                    self._task_log_callback,
                    queue_size=50,
                )
                self._enabled = True
                logger.info(
                    "Flight ROS bridge started (Diff-VLN tool-use): task_topic=%s outcome_topic=%s status_topic=%s",
                    self.task_topic,
                    self.vln_task_outcome_topic,
                    self.vln_command_status_topic,
                )
            except Exception:
                logger.exception("Failed to start flight ROS bridge")
                self._init_failed = True
                return

    def start(self) -> None:
        self._sync_start()

    async def start_async(self, timeout: float = 2.0) -> bool:
        """Asynchronous start, does not block event loop

        Args:
            timeout: Start timeout time, default 2s

        Returns:
            True or False
        """
        if self._enabled:
            return True

        if self._init_failed:
            return False

        try:
            loop = asyncio.get_running_loop()
            await asyncio.wait_for(
                loop.run_in_executor(self._executor, self._sync_start),
                timeout=timeout
            )
            return self._enabled
        except asyncio.TimeoutError:
            logger.warning(
                "Flight ROS bridge启动超时（%s秒），将禁用ROS bridge功能",
                timeout
            )
            with self._init_lock:
                self._init_failed = True
            return False
        except Exception as exc:
            logger.error("Flight ROS bridge异步启动失败: %s", exc)
            with self._init_lock:
                self._init_failed = True
            return False

    def stop(self) -> None:
        """Unregister ROS pub/sub if they were created."""
        for attr in (
            "_outcome_subscriber",
            "_command_status_subscriber",
            "_agent_log_subscriber",
            "_publisher",
        ):
            handle = getattr(self, attr, None)
            if handle is not None:
                try:
                    handle.unregister()
                except Exception:
                    logger.debug("flight %s unregister failed", attr, exc_info=True)
                setattr(self, attr, None)

        with self._state_lock:
            self._active_envelope = None
            self._active_seen_running = False

        self._enabled = False

        if hasattr(self, '_executor'):
            self._executor.shutdown(wait=False)

    def info(self) -> dict[str, object]:
        """Return current bridge configuration."""
        return {
            "enabled": self._enabled,
            "protocol": DIFF_VLN_TOOL_SCHEMA,
            "task_topic": self.task_topic,
            "vln_task_outcome_topic": self.vln_task_outcome_topic,
            "vln_command_status_topic": self.vln_command_status_topic,
            "agent_log_topic": self.agent_log_topic,
            "task_message_type": "quadrotor_msgs/VlnRequest",
            "agent_log_message_type": "std_msgs/String",
            "agent_prompt_log_enabled": self._agent_prompt_log_enabled,
            "agent_prompt_log_file": str(self._agent_prompt_log_path),
        }

    def _append_rostopic_publish_log(
        self,
        envelope: FlightTaskEnvelope,
        msg,
    ) -> None:
        """Persist a copy of the outbound VlnRequest before ROS publish."""
        if not self._agent_prompt_log_enabled:
            return

        header = getattr(msg, "header", None)
        record = {
            "log_version": 2,
            "event": "rostopic_publish",
            "protocol": DIFF_VLN_TOOL_SCHEMA,
            "ts_beijing": _beijing_now_iso(),
            "topic": self.task_topic,
            "header": {
                "seq": getattr(header, "seq", None),
                "frame_id": getattr(header, "frame_id", None),
                "stamp": _serialize_ros_stamp(
                    getattr(header, "stamp", None),
                ),
            },
            "prompt": getattr(msg, "prompt", "") or "",
            "envelope": {
                "flight_session_id": envelope.flight_session_id,
                "chat_id": envelope.chat_id,
                "step_id": envelope.step_id,
                "task_id": envelope.task_id,
                "tool_name": envelope.tool_name,
                "tool_input": envelope.tool_input,
                "title": envelope.title,
                "string": envelope.string,
            },
        }
        log_path = self._agent_prompt_log_path
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(record, ensure_ascii=False, default=str)
            with self._agent_prompt_log_lock:
                with log_path.open("a", encoding="utf-8") as file_obj:
                    file_obj.write(line)
                    file_obj.write("\n")
        except OSError:
            logger.warning(
                "Failed to append VlnRequest publish log to %s",
                log_path,
                exc_info=True,
            )

    def publish_task(self, envelope: FlightTaskEnvelope) -> bool:
        """Publish a task envelope as quadrotor_msgs/VlnRequest (tool-use JSON)."""
        if (
            not self._enabled
            or self._publisher is None
            or self._task_msg_cls is None
            or self._rospy is None
        ):
            logger.warning(
                "Skipping flight task publish because ROS bridge is disabled",
            )
            return False

        try:
            payload_prompt = envelope.vln_request_prompt
            msg = self._task_msg_cls()
            msg.header.seq = self._publish_seq
            msg.header.stamp = self._rospy.Time.now()
            msg.header.frame_id = self._build_frame_id(envelope)
            msg.prompt = payload_prompt
        except ValueError:
            logger.exception(
                "Skipping flight task publish because tool-use payload is invalid: tool=%s input=%r",
                envelope.tool_name,
                envelope.tool_input,
            )
            return False

        self._append_rostopic_publish_log(envelope, msg)

        with self._state_lock:
            self._active_envelope = envelope
            self._active_seen_running = False

        try:
            self._publisher.publish(msg)
            self._publish_seq += 1
            return True
        except Exception:
            with self._state_lock:
                if self._active_envelope is envelope:
                    self._active_envelope = None
                    self._active_seen_running = False
            logger.exception("Failed to publish flight task envelope")
            return False

    @staticmethod
    def _build_frame_id(envelope: FlightTaskEnvelope) -> str:
        """Encode CoPaw correlation metadata into header.frame_id."""
        return f"copaw/{envelope.flight_session_id}/{envelope.step_id}"

    @classmethod
    def _serialize_ros_value(cls, value, *, depth: int = 0):
        """Convert ROS message objects into JSON-serializable Python values."""
        max_depth = _int_env("COPAW_FLIGHT_LOG_MAX_DEPTH", 6)
        if depth >= max_depth:
            return cls._truncate_text(str(value))

        if value is None or isinstance(value, (bool, int, float)):
            return value

        if isinstance(value, str):
            return cls._truncate_text(value)

        if isinstance(value, (bytes, bytearray)):
            return f"<{len(value)} bytes>"

        to_sec = getattr(value, "to_sec", None)
        if callable(to_sec):
            try:
                return to_sec()
            except Exception:
                pass

        if isinstance(value, (list, tuple)):
            max_items = _int_env("COPAW_FLIGHT_LOG_MAX_LIST_ITEMS", 50)
            items = [
                cls._serialize_ros_value(item, depth=depth + 1)
                for item in value[:max_items]
            ]
            if len(value) > max_items:
                items.append({"__truncated_items__": len(value) - max_items})
            return items

        if isinstance(value, dict):
            return {
                str(key): cls._serialize_ros_value(item, depth=depth + 1)
                for key, item in value.items()
            }

        slots = getattr(value, "__slots__", None)
        if slots:
            payload = {}
            for slot in slots:
                if slot.startswith("_"):
                    continue
                try:
                    payload[slot] = cls._serialize_ros_value(
                        getattr(value, slot),
                        depth=depth + 1,
                    )
                except Exception:
                    payload[slot] = "<unavailable>"
            if payload:
                return payload

        return cls._truncate_text(str(value))

    @staticmethod
    def _truncate_text(text: str) -> str:
        max_len = _int_env("COPAW_FLIGHT_LOG_MAX_STRING_LENGTH", 4000)
        if len(text) <= max_len:
            return text
        return text[:max_len] + "...<truncated>"

    def _emit_status_event(self, status_event: FlightStatusEvent) -> None:
        try:
            self._on_status_event(status_event)
        except Exception:
            logger.exception("Flight status event callback handler failed")

    def _vln_task_outcome_callback(self, msg) -> None:
        text = str(getattr(msg, "data", "") or "").strip()
        classified = classify_vln_outcome(text)
        if classified is None:
            return

        envelope_to_emit: FlightTaskEnvelope | None = None
        with self._state_lock:
            if self._active_envelope is None:
                return
            if classified == "running":
                if self._active_seen_running:
                    return
                self._active_seen_running = True
                envelope_to_emit = self._active_envelope
            else:
                if not self._active_seen_running:
                    return
                envelope_to_emit = self._active_envelope
                self._active_envelope = None
                self._active_seen_running = False

        self._emit_status_event(
            FlightStatusEvent(
                flight_session_id=envelope_to_emit.flight_session_id,
                chat_id=envelope_to_emit.chat_id,
                step_id=envelope_to_emit.step_id,
                task_id=envelope_to_emit.task_id,
                status=classified,
                detail=text,
                raw_payload={
                    "source": "diff_vln.monitor.task_outcome",
                    "tool_name": envelope_to_emit.tool_name,
                    "outcome": text,
                },
            )
        )

    def _vln_command_status_callback(self, msg) -> None:
        try:
            code = int(getattr(msg, "data", -1))
        except (TypeError, ValueError):
            return

        envelope_to_emit: FlightTaskEnvelope | None = None
        with self._state_lock:
            if self._active_envelope is None:
                return
            if code == 0:  # kCommandStatusRunning
                self._active_seen_running = True
                return
            if code in (1, 2) and self._active_seen_running:
                envelope_to_emit = self._active_envelope
                self._active_envelope = None
                self._active_seen_running = False

        if envelope_to_emit is None:
            return

        self._emit_status_event(
            FlightStatusEvent(
                flight_session_id=envelope_to_emit.flight_session_id,
                chat_id=envelope_to_emit.chat_id,
                step_id=envelope_to_emit.step_id,
                task_id=envelope_to_emit.task_id,
                status="done",
                detail=f"Diff-VLN command_status={code}",
                raw_payload={
                    "source": "diff_vln.monitor.command_status",
                    "tool_name": envelope_to_emit.tool_name,
                    "command_status": code,
                },
            )
        )

    def _task_log_callback(self, msg) -> None:
        raw = getattr(msg, "data", "")
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError("agent log payload must be a JSON object")
            record = payload.get("record")
            if isinstance(record, dict):
                merged_payload = dict(payload)
                merged_payload.update(record)
                payload = merged_payload
            entry = FlightTaskLogEntry.model_validate(payload)
        except Exception:
            logger.warning(
                "Ignoring invalid flight task log payload: %r",
                raw,
                exc_info=True,
            )
            return

        self._emit_status_event(entry.to_status_event())