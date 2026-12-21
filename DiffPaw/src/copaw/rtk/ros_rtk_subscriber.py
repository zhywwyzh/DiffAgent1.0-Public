#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ROS RTK subscriber - obtaining the latest positions from RTK topics on the drone side."""
from __future__ import annotations

import asyncio
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import importlib
import logging
import math
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

_DEFAULT_TOPIC = "/rtk/gps_position"
_DEFAULT_MESSAGE_PACKAGE = "quadrotor_msgs"
_DEFAULT_SAVE_PATH = "data/rtk/navigate.txt"
_DEFAULT_HISTORY_LIMIT = 1000


def _resolve_save_path(path: str) -> str:
    from pathlib import Path
    if Path(path).is_absolute():
        return path
    copaw_root = Path(__file__).parent.parent.parent.parent
    return str(copaw_root / path)


class ROSRTKSubscriber:
    def __init__(
        self,
        topic_name: Optional[str] = None,
        message_package: Optional[str] = None,
        save_to_file: bool = True,
        save_file_path: Optional[str] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._topic_name = topic_name or os.getenv("COPAW_RTK_TOPIC", _DEFAULT_TOPIC)
        self._message_package = message_package or os.getenv(
            "COPAW_RTK_MESSAGE_PACKAGE",
            _DEFAULT_MESSAGE_PACKAGE,
        )
        self._save_to_file = save_to_file
        raw_path = save_file_path or _DEFAULT_SAVE_PATH
        self._save_file_path = _resolve_save_path(raw_path)
        self._latest_location: Optional[tuple[float, float]] = None
        self._latest_altitude: Optional[float] = None
        self._latest_heading: Optional[float] = None
        self._latest_quality: Optional[int] = None
        self._latest_quality_desc: Optional[str] = None
        self._latest_satellites: Optional[int] = None
        self._latest_hdop: Optional[float] = None
        self._last_update_time: Optional[float] = None
        self._last_ros_timestamp: Optional[float] = None
        self._update_count = 0
        self._saved_count = 0
        self._history = deque(maxlen=_DEFAULT_HISTORY_LIMIT)
        self._subscriber = None
        self._initialized = False
        self._init_lock = threading.Lock()
        self._init_failed = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rtk_init")

        if self._save_to_file:
            self._ensure_save_directory()

    @property
    def topic_name(self) -> str:
        return self._topic_name

    def _ensure_save_directory(self) -> None:
        """确保保存目录存在"""
        save_path = Path(self._save_file_path)
        if save_path.parent and not save_path.parent.exists():
            try:
                save_path.parent.mkdir(parents=True, exist_ok=True)
                logger.info(f"创建RTK数据保存目录: {save_path.parent}")
            except Exception as e:
                logger.error(f"创建保存目录失败: {e}")

    def _save_location_to_file(
        self,
        longitude: float,
        latitude: float,
        altitude: float,
        quality_desc: str,
        satellites: int,
        hdop: float,
    ) -> None:
        """保存RTK位置到文件"""
        if not self._save_to_file:
            return

        try:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            line = (
                f"{timestamp} | "
                f"经度: {longitude:.8f} | "
                f"纬度: {latitude:.8f} | "
                f"质量: {quality_desc} | "
                f"卫星: {satellites} | "
                f"HDOP: {hdop} | "
                f"海拔: {altitude:.2f}m\n"
            )

            # 追加写入文件
            with open(self._save_file_path, 'a', encoding='utf-8') as f:
                f.write(line)

            self._saved_count += 1

        except Exception as e:
            logger.error(f"保存RTK位置到文件失败: {e}")

    def _sync_initialize(self) -> bool:
        """Synchronization initialization (executed in the thread pool to avoid blocking event loops)"""
        with self._init_lock:
            if self._initialized:
                return True

            if self._init_failed:
                return False

            try:
                import rospy

                message_module = importlib.import_module(f"{self._message_package}.msg")
                gps_message_cls = getattr(message_module, "GPSPosition")

                if not rospy.core.is_initialized():
                    rospy.init_node(
                        "copaw_rtk_subscriber",
                        anonymous=True,
                        disable_signals=True,
                    )
                    logger.info("CoPaw RTK ROS node initialized")

                self._subscriber = rospy.Subscriber(
                    self._topic_name,
                    gps_message_cls,
                    self._callback,
                    queue_size=10,
                )
                self._initialized = True
                logger.info(
                    "RTK ROS subscriber initialized: topic=%s, message_package=%s",
                    self._topic_name,
                    self._message_package,
                )
                return True
            except ImportError as exc:
                logger.error(
                    "导入 RTK ROS 依赖失败: %s。请确认已经 source 包含 %s 的 ROS 工作区。",
                    exc,
                    self._message_package,
                )
                self._init_failed = True
                return False
            except Exception as exc:  # pylint: disable=broad-except
                logger.error("初始化 RTK ROS 订阅器失败: %s", exc)
                self._init_failed = True
                return False

    def initialize(self) -> bool:
        return self._sync_initialize()

    async def initialize_async(self, timeout: float = 2.0) -> bool:
        """Asynchronous initialization, does not block event loop

        Args:
            timeout: Initialization timeout time, default 2 s

        Returns:
            True or False
        """
        if self._initialized:
            return True

        if self._init_failed:
            return False

        try:
            loop = asyncio.get_running_loop()
            result = await asyncio.wait_for(
                loop.run_in_executor(self._executor, self._sync_initialize),
                timeout=timeout
            )
            return result
        except asyncio.TimeoutError:
            logger.warning(
                "RTK订阅器初始化超时（%s秒），将禁用RTK功能",
                timeout
            )
            with self._init_lock:
                self._init_failed = True
            return False
        except Exception as exc:
            logger.error("RTK订阅器异步初始化失败: %s", exc)
            with self._init_lock:
                self._init_failed = True
            return False

    def _callback(self, msg: Any) -> None:
        try:
            ros_timestamp = None
            header = getattr(msg, "header", None)
            if header is not None and hasattr(header, "stamp"):
                try:
                    ros_timestamp = float(header.stamp.to_sec())
                except Exception:  # pylint: disable=broad-except
                    ros_timestamp = None

            longitude = float(msg.longitude)
            latitude = float(msg.latitude)
            altitude = float(msg.altitude)
            heading_raw = getattr(msg, "heading", float("nan"))
            heading = None
            try:
                heading_value = float(heading_raw)
                if math.isfinite(heading_value):
                    heading = heading_value
            except Exception:  # pylint: disable=broad-except
                heading = None
            quality = int(msg.quality)
            quality_desc = str(msg.quality_desc)
            satellites = int(msg.satellites)
            hdop = float(msg.hdop)
            point_timestamp = ros_timestamp if ros_timestamp is not None else time.time()
            history_point = {
                "lng": longitude,
                "lat": latitude,
                "altitude": altitude,
                "heading": heading,
                "quality": quality,
                "quality_desc": quality_desc,
                "satellites": satellites,
                "hdop": hdop,
                "timestamp": datetime.fromtimestamp(
                    point_timestamp,
                ).isoformat(),
            }

            with self._lock:
                self._latest_location = (longitude, latitude)
                self._latest_altitude = altitude
                self._latest_heading = heading
                self._latest_quality = quality
                self._latest_quality_desc = quality_desc
                self._latest_satellites = satellites
                self._latest_hdop = hdop
                self._last_update_time = time.time()
                self._last_ros_timestamp = ros_timestamp
                self._update_count += 1
                self._history.append(history_point)

            # 保存到文件（在锁外执行，避免阻塞）
            self._save_location_to_file(
                longitude, latitude, altitude,
                quality_desc, satellites, hdop
            )

        except Exception as exc:  # pylint: disable=broad-except
            logger.error("处理 RTK ROS 消息时出错: %s", exc)

    def get_location(self) -> Optional[tuple[float, float]]:
        with self._lock:
            return self._latest_location

    def get_altitude(self) -> Optional[float]:
        with self._lock:
            return self._latest_altitude

    def get_heading(self) -> Optional[float]:
        with self._lock:
            return self._latest_heading

    def get_quality(self) -> Optional[int]:
        with self._lock:
            return self._latest_quality

    def get_quality_desc(self) -> Optional[str]:
        with self._lock:
            return self._latest_quality_desc

    def get_age_seconds(self) -> Optional[float]:
        with self._lock:
            if self._last_update_time is None:
                return None
            return time.time() - self._last_update_time

    def is_fresh(self, max_age_seconds: float = 10.0) -> bool:
        age = self.get_age_seconds()
        return age is not None and age <= max_age_seconds

    def get_update_count(self) -> int:
        with self._lock:
            return self._update_count

    def get_current_snapshot(self) -> Optional[dict[str, object]]:
        with self._lock:
            if self._latest_location is None:
                return None
            timestamp = self._last_ros_timestamp
            if timestamp is None:
                timestamp = self._last_update_time
            return {
                "lng": float(self._latest_location[0]),
                "lat": float(self._latest_location[1]),
                "altitude": self._latest_altitude,
                "heading": self._latest_heading,
                "quality": self._latest_quality,
                "quality_desc": self._latest_quality_desc,
                "satellites": self._latest_satellites,
                "hdop": self._latest_hdop,
                "timestamp": (
                    datetime.fromtimestamp(float(timestamp)).isoformat()
                    if timestamp is not None
                    else None
                ),
            }

    def get_history_snapshot(self) -> list[dict[str, object]]:
        with self._lock:
            return [dict(item) for item in self._history]

    def get_stats(self) -> dict[str, object]:
        with self._lock:
            return {
                "topic_name": self._topic_name,
                "message_package": self._message_package,
                "location": self._latest_location,
                "altitude": self._latest_altitude,
                "heading": self._latest_heading,
                "quality": self._latest_quality,
                "quality_desc": self._latest_quality_desc,
                "satellites": self._latest_satellites,
                "hdop": self._latest_hdop,
                "update_count": self._update_count,
                "saved_count": self._saved_count,
                "history_size": len(self._history),
                "save_to_file": self._save_to_file,
                "save_file_path": self._save_file_path,
                "data_age_seconds": self.get_age_seconds(),
                "last_ros_timestamp": self._last_ros_timestamp,
                "initialized": self._initialized,
            }

    def is_initialized(self) -> bool:
        return self._initialized

    def shutdown(self) -> None:
        if self._subscriber is not None:
            self._subscriber.unregister()
            self._subscriber = None
            self._initialized = False
            logger.info("RTK ROS subscriber shutdown complete")

        if hasattr(self, '_executor'):
            self._executor.shutdown(wait=False)


_rtk_subscriber: Optional[ROSRTKSubscriber] = None
_subscriber_lock = threading.Lock()



def get_rtk_subscriber() -> ROSRTKSubscriber:
    global _rtk_subscriber
    if _rtk_subscriber is None:
        with _subscriber_lock:
            if _rtk_subscriber is None:
                _rtk_subscriber = ROSRTKSubscriber()
    return _rtk_subscriber



def initialize_rtk_subscriber() -> bool:
    return get_rtk_subscriber().initialize()


async def initialize_rtk_subscriber_async(timeout: float = 5.0) -> bool:
    return await get_rtk_subscriber().initialize_async(timeout=timeout)
