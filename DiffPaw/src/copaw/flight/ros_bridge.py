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
    """Default NDJSON path for outbound AgentPrompt payloads (repo data/logs)."""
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
    """Publish flight tasks, normalize agent logs into status events, and append ROS topic logs."""

    def __init__(
        self,
        on_status_event: Callable[[FlightStatusEvent], None],
    ) -> None:
        self.task_topic = os.environ.get(
            "COPAW_FLIGHT_TASK_TOPIC",
            "agent_prompt",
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
        self._agent_log_subscriber = None
        self._enabled = False
        self._publish_seq = 0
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
                from quadrotor_msgs.msg import AgentPrompt  # type: ignore
                from std_msgs.msg import String  # type: ignore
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
            self._task_msg_cls = AgentPrompt

            try:
                if not rospy.core.is_initialized():
                    rospy.init_node(
                        self.node_name,
                        anonymous=True,
                        disable_signals=True,
                    )

                self._publisher = rospy.Publisher(
                    self.task_topic,
                    AgentPrompt,
                    queue_size=10,
                )
                self._agent_log_subscriber = rospy.Subscriber(
                    self.agent_log_topic,
                    String,
                    self._task_log_callback,
                    queue_size=50,
                )
                self._enabled = True
                logger.info(
                    "Flight ROS bridge started: task_topic=%s agent_log_topic=%s",
                    self.task_topic,
                    self.agent_log_topic,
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
        if self._agent_log_subscriber is not None:
            try:
                self._agent_log_subscriber.unregister()
            except Exception:
                logger.debug(
                    "flight agent_log subscriber unregister failed",
                    exc_info=True,
                )
            self._agent_log_subscriber = None

        if self._publisher is not None:
            try:
                self._publisher.unregister()
            except Exception:
                logger.debug("flight publisher unregister failed", exc_info=True)
            self._publisher = None

        self._enabled = False

        if hasattr(self, '_executor'):
            self._executor.shutdown(wait=False)

    def info(self) -> dict[str, object]:
        """Return current bridge configuration."""
        return {
            "enabled": self._enabled,
            "task_topic": self.task_topic,
            "agent_log_topic": self.agent_log_topic,
            "task_message_type": "quadrotor_msgs/AgentPrompt",
            "agent_log_message_type": "std_msgs/String",
            "agent_prompt_log_enabled": self._agent_prompt_log_enabled,
            "agent_prompt_log_file": str(self._agent_prompt_log_path),
        }

    def _append_rostopic_publish_log(
        self,
        envelope: FlightTaskEnvelope,
        msg,
    ) -> None:
        """Persist a copy of the outbound AgentPrompt before ROS publish."""
        if not self._agent_prompt_log_enabled:
            return

        header = getattr(msg, "header", None)
        record = {
            "log_version": 1,
            "event": "rostopic_publish",
            "ts_beijing": _beijing_now_iso(),
            "topic": self.task_topic,
            "header": {
                "seq": getattr(header, "seq", None),
                "frame_id": getattr(header, "frame_id", None),
                "stamp": _serialize_ros_stamp(
                    getattr(header, "stamp", None),
                ),
            },
            "task_id": list(getattr(msg, "task_id", []) or []),
            "prompt": getattr(msg, "prompt", "") or "",
            "envelope": {
                "flight_session_id": envelope.flight_session_id,
                "chat_id": envelope.chat_id,
                "step_id": envelope.step_id,
                "task_id": envelope.task_id,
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
                "Failed to append agent prompt publish log to %s",
                log_path,
                exc_info=True,
            )

    def publish_task(self, envelope: FlightTaskEnvelope) -> bool:
        """Publish a task envelope as quadrotor_msgs/AgentPrompt."""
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
            msg = self._task_msg_cls()
            msg.header.seq = self._publish_seq
            msg.header.stamp = self._rospy.Time.now()
            msg.header.frame_id = self._build_frame_id(envelope)
            msg.task_id = envelope.ros_task_ids
            msg.prompt = envelope.prompt
        except ValueError:
            logger.exception(
                "Skipping flight task publish because task_id is not ROS-publishable: %s",
                envelope.task_id,
            )
            return False

        self._append_rostopic_publish_log(envelope, msg)

        try:
            self._publisher.publish(msg)
            self._publish_seq += 1
            return True
        except Exception:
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

        status_event = entry.to_status_event()

        try:
            self._on_status_event(status_event)
        except Exception:
            logger.exception("Flight status event callback handler failed")