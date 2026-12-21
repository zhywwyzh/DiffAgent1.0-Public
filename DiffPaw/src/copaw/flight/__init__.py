# -*- coding: utf-8 -*-
"""Flight-task orchestration helpers for CoPaw."""
from __future__ import annotations

from typing import TYPE_CHECKING

from .models import (
    DEFAULT_FLIGHT_TASK_ID,
    EXPLORATION_FLIGHT_TASK_ID,
    FlightSession,
    FlightSessionStatus,
    FlightStatusEvent,
    FlightTaskEnvelope,
    FlightTaskLogEntry,
    FlightTaskStep,
    FlightStepStatus,
    INDOOR_NAVIGATION_FLIGHT_TASK_ID,
    MAP_SEARCH_FLIGHT_TASK_ID,
    OUTDOOR_NAVIGATION_FLIGHT_TASK_ID,
    ROS_TASK_ID_CAPABILITIES,
    ROS_TASK_ID_CODE_BY_NAME,
    TRACKING_FLIGHT_TASK_ID,
    build_ros_task_capability_guide,
    get_flight_task_name_by_wire_id,
    get_ros_task_wire_id,
    is_exploration_command_text,
    normalize_flight_task_id,
    resolve_flight_task_id,
)

if TYPE_CHECKING:
    from .service import FlightService

__all__ = [
    "build_ros_task_capability_guide",
    "DEFAULT_FLIGHT_TASK_ID",
    "EXPLORATION_FLIGHT_TASK_ID",
    "FlightService",
    "FlightSession",
    "FlightSessionStatus",
    "FlightStatusEvent",
    "FlightTaskEnvelope",
    "FlightTaskLogEntry",
    "FlightTaskStep",
    "FlightStepStatus",
    "INDOOR_NAVIGATION_FLIGHT_TASK_ID",
    "MAP_SEARCH_FLIGHT_TASK_ID",
    "OUTDOOR_NAVIGATION_FLIGHT_TASK_ID",
    "get_flight_task_name_by_wire_id",
    "get_ros_task_wire_id",
    "is_exploration_command_text",
    "normalize_flight_task_id",
    "ROS_TASK_ID_CAPABILITIES",
    "ROS_TASK_ID_CODE_BY_NAME",
    "resolve_flight_task_id",
    "TRACKING_FLIGHT_TASK_ID",
]


def __getattr__(name: str):
    if name == "FlightService":
        from .service import FlightService
        return FlightService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
