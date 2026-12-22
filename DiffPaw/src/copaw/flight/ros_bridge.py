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
from .exec_tools import DIFF_EXEC_EVENT_SCHEMA, DIFF_EXEC_TOOL_SCHEMA, classify_exec_outcome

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
    """Default NDJSON path for outbound ExecRequest payloads (repo data/logs)."""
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
    """Publish Diff-Exec tool-use ExecRequests and normalize Diff-Exec status events."""

    def __init__(
        self,
        on_status_event: Callable[[FlightStatusEvent], None],
    ) -> None:
        self.task_topic = os.environ.get(
            "COPAW_FLIGHT_TASK_TOPIC",
            "/exec/input/request",
        )
        self.exec_task_event_topic = os.environ.get(
            "COPAW_EXEC_TASK_EVENT_TOPIC",
            "/monitor/task_event",
        )
        self.exec_task_outcome_topic = os.environ.get(
            "COPAW_EXEC_TASK_OUTCOME_TOPIC",
            "/monitor/task_outcome",
        )
        self.exec_command_status_topic = os.environ.get(
            "COPAW_EXEC_COMMAND_STATUS_TOPIC",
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
        self._event_subscriber = None
        self._outcome_subscriber = None
        self._command_status_subscriber = None
        self._agent_log_subscriber = None
        self._enabled = False
        self._publish_seq = 0
        self._state_lock = threading.Lock()
        self._active_requests: dict[str | None, FlightTaskEnvelope] = {}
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
                from quadrotor_msgs.msg import ExecRequest  # type: ignore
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
            self._task_msg_cls = ExecRequest

            try:
                if not rospy.core.is_initialized():
                    rospy.init_node(
                        self.node_name,
                        anonymous=True,
                        disable_signals=True,
                    )

                self._publisher = rospy.Publisher(
                    self.task_topic,
                    ExecRequest,
                    queue_size=10,
                )
                if self.exec_task_event_topic:
                    self._event_subscriber = rospy.Subscriber(
                        self.exec_task_event_topic,
                        String,
                        self._exec_task_event_callback,
                        queue_size=50,
                    )
                else:
                    self._outcome_subscriber = rospy.Subscriber(
                        self.exec_task_outcome_topic,
                        String,
                        self._exec_task_outcome_callback,
                        queue_size=50,
                    )
                    self._agent_log_subscriber = rospy.Subscriber(
                        self.agent_log_topic,
                        String,
                        self._task_log_callback,
                        queue_size=50,
                    )
                self._command_status_subscriber = rospy.Subscriber(
                    self.exec_command_status_topic,
                    Int32,
                    self._exec_command_status_callback,
                    queue_size=50,
                )
                self._enabled = True
                logger.info(
                    "Flight ROS bridge started: task_topic=%s event_topic=%s outcome_topic=%s status_topic=%s",
                    self.task_topic,
                    self.exec_task_event_topic,
                    self.exec_task_outcome_topic,
                    self.exec_command_status_topic,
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
            "_event_subscriber",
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
            self._active_requests.clear()
            self._active_seen_running = False

        self._enabled = False

        if hasattr(self, '_executor'):
            self._executor.shutdown(wait=False)

    def info(self) -> dict[str, object]:
        """Return current bridge configuration."""
        return {
            "enabled": self._enabled,
            "protocol": DIFF_EXEC_TOOL_SCHEMA,
            "task_topic": self.task_topic,
            "exec_task_event_topic": self.exec_task_event_topic,
            "exec_task_outcome_topic": self.exec_task_outcome_topic,
            "exec_command_status_topic": self.exec_command_status_topic,
            "agent_log_topic": self.agent_log_topic,
            "task_message_type": "quadrotor_msgs/ExecRequest",
            "agent_log_message_type": "std_msgs/String",
            "agent_prompt_log_enabled": self._agent_prompt_log_enabled,
            "agent_prompt_log_file": str(self._agent_prompt_log_path),
        }

    def _append_rostopic_publish_log(
        self,
        envelope: FlightTaskEnvelope,
        msg,
    ) -> None:
        """Persist a copy of the outbound ExecRequest before ROS publish."""
        if not self._agent_prompt_log_enabled:
            return

        header = getattr(msg, "header", None)
        record = {
            "log_version": 2,
            "event": "rostopic_publish",
            "protocol": DIFF_EXEC_TOOL_SCHEMA,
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
                "Failed to append ExecRequest publish log to %s",
                log_path,
                exc_info=True,
            )

    def publish_task(self, envelope: FlightTaskEnvelope) -> bool:
        """Publish ExecRequest, raising ValueError for an invalid wire payload."""
        payload_prompt = envelope.exec_request_prompt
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

        msg = self._task_msg_cls()
        msg.header.seq = self._publish_seq
        msg.header.stamp = self._rospy.Time.now()
        msg.header.frame_id = envelope.request_id
        msg.prompt = payload_prompt

        self._append_rostopic_publish_log(envelope, msg)

        # A legacy producer can only describe the most recently sent step.
        key = envelope.request_id if self.exec_task_event_topic else None
        with self._state_lock:
            self._active_requests[key] = envelope
            self._active_seen_running = False

        try:
            self._publisher.publish(msg)
            self._publish_seq += 1
            return True
        except Exception:
            with self._state_lock:
                if self._active_requests.get(key) is envelope:
                    del self._active_requests[key]
            logger.exception("Failed to publish flight task envelope")
            return False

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

    def _exec_task_event_callback(self, msg) -> None:
        try:
            event = json.loads(msg.data)
            if not isinstance(event, dict) or event.get("schema") != DIFF_EXEC_EVENT_SCHEMA:
                raise ValueError(f"expected {DIFF_EXEC_EVENT_SCHEMA}")
            request_id = event["request_id"]
            status = event["status"]
            outcome = event["outcome"]
            if not isinstance(request_id, str) or status not in ("running", "done", "fail"):
                raise ValueError("invalid request_id or status")
            if not isinstance(outcome, str) or not outcome:
                raise ValueError("missing task outcome")
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("Invalid Diff-Exec task event: %s", exc)
            return

        with self._state_lock:
            envelope = self._active_requests.get(request_id)
            if envelope is None:
                logger.debug("Unmatched Diff-Exec task event: %r", request_id)
                return
            if status != "running":
                del self._active_requests[request_id]
        self._emit_exec_status(envelope, status, outcome, "task_event", event)

    def _exec_task_outcome_callback(self, msg) -> None:
        text = str(msg.data).strip()
        status = classify_exec_outcome(text)
        if status is None:
            return
        with self._state_lock:
            envelope = self._active_requests.get(None)
            if envelope is None:
                return
            if status == "running":
                if self._active_seen_running:
                    return
                self._active_seen_running = True
            else:
                if not self._active_seen_running:
                    return
                del self._active_requests[None]
        self._emit_exec_status(envelope, status, text, "task_outcome", {"outcome": text})

    def _emit_exec_status(
        self,
        envelope: FlightTaskEnvelope,
        status: str,
        text: str,
        source: str,
        payload: dict,
    ) -> None:
        self._emit_status_event(
            FlightStatusEvent(
                flight_session_id=envelope.flight_session_id,
                chat_id=envelope.chat_id,
                step_id=envelope.step_id,
                task_id=envelope.task_id,
                status=status,
                detail=text,
                raw_payload={
                    **payload,
                    "source": f"diff_exec.monitor.{source}",
                    "tool_name": envelope.tool_name,
                },
            )
        )

    @staticmethod
    def _exec_command_status_callback(msg) -> None:
        # Neither the running code nor the two completion codes carry identity
        # or a success bit. Only the selected outcome channel drives steps.
        logger.debug("Diff-Exec command_status=%s", msg.data)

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
