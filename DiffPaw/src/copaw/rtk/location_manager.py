#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RTK 位置管理器 - CoPaw 端仅负责 ROS 订阅结果缓存与 fallback。"""
from __future__ import annotations

import logging
import os
import threading
from typing import Optional

logger = logging.getLogger(__name__)

_DEFAULT_MAX_AGE_SECONDS = 10.0


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        logger.warning("环境变量 %s=%r 无法解析为浮点数，回退到默认值 %.1f", name, raw, default)
        return default


def _normalize_location(location: Optional[tuple[float, float] | list[float]]) -> Optional[tuple[float, float]]:
    if location is None:
        return None
    if len(location) != 2:
        logger.warning("备用位置格式不合法: %r", location)
        return None
    return (float(location[0]), float(location[1]))


class RTKLocationManager:
    """线程安全的 RTK 位置管理器。"""

    _instance: Optional["RTKLocationManager"] = None
    _instance_lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if getattr(self, "_manager_initialized", False):
            return

        self._manager_initialized = True
        self._rtk_subscriber = None
        self._fallback_location: Optional[tuple[float, float]] = None
        self._use_rtk = True
        self._max_age_seconds = _float_env("COPAW_RTK_MAX_AGE_SECONDS", _DEFAULT_MAX_AGE_SECONDS)

    def initialize(
        self,
        fallback_location: Optional[tuple[float, float] | list[float]] = None,
        max_age_seconds: Optional[float] = None,
    ) -> bool:
        """初始化 ROS RTK 订阅管理器。"""
        self._fallback_location = _normalize_location(fallback_location)
        if max_age_seconds is not None:
            self._max_age_seconds = float(max_age_seconds)

        try:
            from .ros_rtk_subscriber import get_rtk_subscriber, initialize_rtk_subscriber

            if not initialize_rtk_subscriber():
                logger.warning("RTK ROS 订阅器初始化失败，将保留 fallback 位置")
                return False

            self._rtk_subscriber = get_rtk_subscriber()
            logger.info(
                "RTK 位置管理器初始化成功: topic=%s, freshness_window=%.1fs",
                self._rtk_subscriber.topic_name,
                self._max_age_seconds,
            )
            return True
        except Exception as exc:  # pylint: disable=broad-except
            logger.error("初始化 RTK 位置管理器失败: %s", exc)
            return False

    def get_current_location(self) -> Optional[tuple[float, float]]:
        """优先返回新鲜 RTK 位置，否则返回 fallback 位置。"""
        if self._use_rtk and self._rtk_subscriber:
            rtk_location = self._rtk_subscriber.get_location()
            if rtk_location and self._rtk_subscriber.is_fresh(self._max_age_seconds):
                return rtk_location
        return self._fallback_location

    def get_rtk_location(self) -> Optional[tuple[float, float]]:
        """返回最近一次 RTK 位置，不做 fallback。"""
        if self._rtk_subscriber is None:
            return None
        return self._rtk_subscriber.get_location()

    def is_rtk_available(self) -> bool:
        """RTK 已初始化且数据仍在有效窗口内。"""
        if self._rtk_subscriber is None or not self._rtk_subscriber.is_initialized():
            return False
        return self._rtk_subscriber.is_fresh(self._max_age_seconds)

    def set_use_rtk(self, use_rtk: bool) -> None:
        self._use_rtk = bool(use_rtk)
        logger.info("RTK 使用状态更新为: %s", "启用" if self._use_rtk else "禁用")

    def set_fallback_location(self, longitude: float, latitude: float) -> None:
        self._fallback_location = (float(longitude), float(latitude))
        logger.info("RTK fallback 位置已更新: 经度=%s, 纬度=%s", longitude, latitude)

    def get_stats(self) -> dict:
        stats = {
            "use_rtk": self._use_rtk,
            "fallback_location": self._fallback_location,
            "max_age_seconds": self._max_age_seconds,
        }
        if self._rtk_subscriber is not None:
            stats.update(self._rtk_subscriber.get_stats())
        return stats

    @classmethod
    def get_instance(cls) -> "RTKLocationManager":
        return cls()



def get_current_drone_location() -> Optional[tuple[float, float]]:
    """获取当前无人机位置。"""
    return RTKLocationManager.get_instance().get_current_location()



def is_rtk_available() -> bool:
    """检查 RTK 是否可用。"""
    return RTKLocationManager.get_instance().is_rtk_available()



def initialize_rtk_from_config() -> bool:
    """从 CoPaw 配置与环境变量初始化 RTK 订阅模式。"""
    if not _bool_env("RTK_ENABLED", True):
        logger.info("RTK 已通过 RTK_ENABLED 显式禁用")
        return False

    try:
        from copaw.config import load_config

        cfg = load_config()
        tools_cfg = getattr(cfg, "tools", None)
        nav_cfg = getattr(tools_cfg, "amap_navigation", None) if tools_cfg else None
        fallback_location = None

        default_location = getattr(nav_cfg, "default_drone_location", None) if nav_cfg else None
        if default_location is not None:
            fallback_location = _normalize_location(default_location)

        manager = RTKLocationManager.get_instance()
        success = manager.initialize(
            fallback_location=fallback_location,
            max_age_seconds=_float_env("COPAW_RTK_MAX_AGE_SECONDS", _DEFAULT_MAX_AGE_SECONDS),
        )
        if success:
            logger.info("CoPaw RTK 初始化成功，当前模式为 ROS topic 订阅")
        else:
            logger.warning("CoPaw RTK 初始化失败，将继续使用 fallback 位置")
        return success
    except Exception as exc:  # pylint: disable=broad-except
        logger.error("从配置初始化 RTK 时出错: %s", exc)
        return False
