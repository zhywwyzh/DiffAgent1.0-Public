# -*- coding: utf-8 -*-
from agentscope.tool import (
    execute_python_code,
    view_text_file,
    write_text_file,
)

from .amap_navigation import (
    amap_navigation,
    convert_navigation_result_to_ros_waypoints,
    convert_navigation_result_to_ros_prompt,
)
from .file_io import (
    read_file,
    write_file,
    edit_file,
    append_file,
)
from .file_search import (
    grep_search,
    glob_search,
)
from .shell import execute_shell_command
from .send_file import send_file_to_user
from .browser_control import browser_use
from .desktop_screenshot import desktop_screenshot
from .memory_search import (
    create_memory_search_tool,
    create_long_term_memory_search_tool,
)
from .rag_answer import create_rag_answer_tool
from .get_current_time import get_current_time
from .weather import get_weather

# 统一从新的 vision_analyze 包导出
from .vision_analyze import (
    BackgroundVisionJob,
    VisionAnalysis,
    VisionEvent,
    VisionEventBus,
    VisionRequest,
    VisionResult,
    VisionService,
    VisionState,
    analyze_current_camera,
    analyze_current_camera_stream,
    capture_ros_mission,
    capture_ros_mission_stream,
    extract_vision_failure_message,
    get_default_vision_service,
    is_background_vision_step,
    observe_video_async,
    observe_video_async_stream,
    record_video,
    record_video_stream,
    summary_video,
    summary_video_stream,
    take_photo,
    take_photo_stream,
    vision_analyze,
    vision_analyze_stream,
    vision_analyze_until_stop,
)

__all__ = [
    "execute_python_code",
    "execute_shell_command",
    "view_text_file",
    "write_text_file",
    "read_file",
    "write_file",
    "edit_file",
    "append_file",
    "grep_search",
    "glob_search",
    "send_file_to_user",
    "desktop_screenshot",
    "browser_use",
    "create_memory_search_tool",
    "create_long_term_memory_search_tool",
    "create_rag_answer_tool",
    "get_current_time",
    "get_weather",
    "amap_navigation",
    "convert_navigation_result_to_ros_waypoints",
    "convert_navigation_result_to_ros_prompt",

    # 新的主视觉 API
    "take_photo",
    "take_photo_stream",
    "record_video",
    "record_video_stream",
    "observe_video_async",
    "observe_video_async_stream",

    # 兼容旧接口
    "vision_analyze",
    "vision_analyze_stream",
    "vision_analyze_until_stop",
    "summary_video",
    "summary_video_stream",
    "capture_ros_mission",
    "capture_ros_mission_stream",
    "analyze_current_camera",
    "analyze_current_camera_stream",
    "extract_vision_failure_message",

    # 运行时 / 数据结构
    "get_default_vision_service",
    "is_background_vision_step",
    "BackgroundVisionJob",
    "VisionService",
    "VisionEvent",
    "VisionEventBus",
    "VisionRequest",
    "VisionResult",
    "VisionAnalysis",
    "VisionState",
]