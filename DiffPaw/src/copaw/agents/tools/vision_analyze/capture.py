
# -*- coding: utf-8 -*-
"""Capture layer for the refactored vision subsystem."""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from .models import CaptureBundle, VisionRequest
from .settings import ResolvedVisionSettings

logger = logging.getLogger(__name__)
_PLAN_APPROVAL_DEMO_MODE_ENV = "COPAW_PLAN_APPROVAL_DEMO_MODE"


def _is_truthy_env(name: str, default: str = "false") -> bool:
    raw = os.environ.get(name, default)
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def _is_demo_mode_enabled() -> bool:
    return _is_truthy_env(_PLAN_APPROVAL_DEMO_MODE_ENV)


def _build_demo_placeholder_frame(
    output_path: Path,
    *,
    topic: str,
    media_kind: str,
) -> str:
    import cv2
    import numpy as np

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas = np.full((720, 1280, 3), 236, dtype=np.uint8)
    cv2.rectangle(canvas, (80, 80), (1200, 640), (214, 214, 214), thickness=2)
    cv2.putText(
        canvas,
        "COPAW DEMO PLACEHOLDER",
        (120, 220),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.4,
        (70, 70, 70),
        3,
        cv2.LINE_AA,
    )
    cv2.putText(
        canvas,
        f"source: {media_kind}",
        (120, 310),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.0,
        (100, 100, 100),
        2,
        cv2.LINE_AA,
    )
    cv2.putText(
        canvas,
        f"topic: {topic}",
        (120, 380),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.8,
        (100, 100, 100),
        2,
        cv2.LINE_AA,
    )
    cv2.putText(
        canvas,
        "demo mode active: ROS publisher unavailable",
        (120, 450),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.8,
        (120, 120, 120),
        2,
        cv2.LINE_AA,
    )
    if not cv2.imwrite(str(output_path), canvas):
        raise RuntimeError(f"无法写入 demo 占位图像: {output_path}")
    return str(output_path)


def _build_demo_photo_bundle(
    *,
    output_path: Path,
    topic: str,
    resolved_topic_type: str,
    started_at: float,
    ended_at: float,
    reason: str,
) -> CaptureBundle:
    output_uri = _build_demo_placeholder_frame(
        output_path,
        topic=topic,
        media_kind="image",
    )
    return CaptureBundle(
        media_kind="image",
        output_uri=output_uri,
        frame_count=1,
        started_at=started_at,
        ended_at=ended_at,
        metadata={
            "topic": topic,
            "topic_type": resolved_topic_type,
            "demo_placeholder": True,
            "demo_placeholder_reason": reason,
        },
    )


def _build_demo_video_bundle(
    *,
    frames_dir: Path,
    topic: str,
    resolved_topic_type: str,
    started_at: float,
    ended_at: float,
    fps: float | None,
    reason: str,
) -> CaptureBundle:
    frame_path = frames_dir / f"{max(started_at, 1.0):.6f}.png"
    output_uri = _build_demo_placeholder_frame(
        frame_path,
        topic=topic,
        media_kind="video",
    )
    return CaptureBundle(
        media_kind="video",
        frame_paths=[output_uri],
        frame_count=1,
        fps=fps or 1.0,
        started_at=started_at,
        ended_at=ended_at,
        metadata={
            "topic": topic,
            "topic_type": resolved_topic_type,
            "frames_dir": str(frames_dir),
            "demo_placeholder": True,
            "demo_placeholder_reason": reason,
        },
    )


def format_ros_env() -> str:
    master = __import__("os").environ.get("ROS_MASTER_URI") or ""
    ros_ip = __import__("os").environ.get("ROS_IP") or ""
    ros_hostname = __import__("os").environ.get("ROS_HOSTNAME") or ""
    return (
        f"ROS_MASTER_URI={master!r} "
        f"ROS_IP={ros_ip!r} "
        f"ROS_HOSTNAME={ros_hostname!r}"
    )


def resolve_topic_type(topic: str, topic_type: str) -> str:
    if topic_type != "auto":
        return topic_type
    normalized_topic = topic.rstrip("/")
    return "compressed" if normalized_topic.endswith("/compressed") else "raw"


def _ensure_ros_dependencies():
    try:
        import cv2  # noqa: F401
        import rospy  # noqa: F401
    except Exception as exc:  # pylint: disable=broad-except
        raise RuntimeError(
            "无法导入 ROS/图像依赖。请确认当前运行环境在 ROS Noetic Docker 中，"
            "并已安装 python3-opencv、rospy。"
        ) from exc


def build_ros_image_decoder(resolved_topic_type: str):
    import cv2
    import numpy as np

    if resolved_topic_type == "compressed":
        from sensor_msgs.msg import CompressedImage  # type: ignore

        def decode_image(msg) -> Any:
            np_arr = np.frombuffer(msg.data, dtype=np.uint8)
            return cv2.imdecode(np_arr, cv2.IMREAD_COLOR)

        return CompressedImage, decode_image

    from sensor_msgs.msg import Image  # type: ignore

    try:
        from cv_bridge import CvBridge
    except Exception as exc:  # pylint: disable=broad-except
        raise RuntimeError(
            "当前导入 cv_bridge 失败。请确认已安装 python3-opencv、rospy，"
            "并且当前环境在 ROS Noetic Docker 中。"
        ) from exc

    bridge = CvBridge()

    def decode_image(msg) -> Any:
        return bridge.imgmsg_to_cv2(msg, desired_encoding="bgr8")

    return Image, decode_image


def _init_ros_node_if_needed(node_name: str) -> None:
    import rospy

    if not getattr(rospy.core, "is_initialized", lambda: False)():
        rospy.init_node(node_name)


def build_existing_asset_bundle(request: VisionRequest) -> CaptureBundle:
    source = request.source
    if source.kind != "file_asset":
        raise RuntimeError("build_existing_asset_bundle 仅支持 file_asset source。")
    path_or_url = source.path_or_url.strip()
    if not path_or_url:
        raise RuntimeError("文件输入为空，无法继续。")
    now = time.time()
    return CaptureBundle(
        media_kind=source.media_kind,
        output_uri=path_or_url,
        frame_count=1 if source.media_kind == "image" else 0,
        started_at=now,
        ended_at=now,
        metadata={"source_kind": source.kind},
    )


def capture_photo_blocking(
    request: VisionRequest,
    run_dir: Path,
    settings: ResolvedVisionSettings,
) -> CaptureBundle:
    _ensure_ros_dependencies()
    import cv2
    import rospy

    if request.source.kind != "ros_topic":
        return build_existing_asset_bundle(request)

    topic = request.source.topic
    wait_timeout_sec = float(request.capture.wait_timeout_sec or 0.0)
    if wait_timeout_sec <= 0:
        raise RuntimeError("wait_timeout_sec 必须大于 0。")

    resolved_topic_type = resolve_topic_type(topic, request.source.topic_type)
    output_root = (
        Path(request.capture.save_dir).expanduser().resolve()
        if request.capture.save_dir
        else run_dir
    )
    output_path = output_root / request.capture.file_name
    output_path.parent.mkdir(parents=True, exist_ok=True)

    logger.info(
        "Vision capture_photo start: topic=%s topic_type=%s wait_timeout_sec=%.2f %s",
        topic,
        resolved_topic_type,
        wait_timeout_sec,
        format_ros_env(),
    )

    _init_ros_node_if_needed(settings.ros.current_camera_node_name)
    msg_cls, decode_image = build_ros_image_decoder(resolved_topic_type)
    subscriber_queue_size = max(1, settings.ros.subscriber_queue_size)
    poll_interval_sec = max(0.01, settings.ros.poll_interval_sec)

    result: dict[str, Any] = {
        "output_uri": "",
        "stamp": None,
        "topic_type": resolved_topic_type,
    }
    lock = threading.Lock()
    done = threading.Event()
    connected = threading.Event()

    def callback(msg) -> None:
        if done.is_set():
            return
        try:
            image = decode_image(msg)
            if image is None:
                logger.warning("Failed to decode ROS image from topic %s", topic)
                return

            stamp = None
            header = getattr(msg, "header", None)
            if header is not None:
                header_stamp = getattr(header, "stamp", None)
                if header_stamp is not None and hasattr(header_stamp, "to_sec"):
                    try:
                        stamp = float(header_stamp.to_sec())
                    except Exception:  # pylint: disable=broad-except
                        stamp = None
            if stamp is None:
                stamp = time.time()

            if not cv2.imwrite(str(output_path), image):
                logger.warning("Failed to write image to %s", output_path)
                return

            with lock:
                result["output_uri"] = str(output_path)
                result["stamp"] = stamp
            done.set()
        except Exception:  # pylint: disable=broad-except
            logger.exception("Failed to capture image from topic %s", topic)

    subscriber = rospy.Subscriber(
        topic,
        msg_cls,
        callback,
        queue_size=subscriber_queue_size,
    )

    started_at = time.time()
    try:
        deadline = time.time() + wait_timeout_sec
        while not done.is_set():
            if rospy.is_shutdown():
                raise RuntimeError("ROS 节点已关闭，无法继续采图。")
            try:
                connections = subscriber.get_num_connections()
            except Exception:  # pylint: disable=broad-except
                connections = 0
            if connections > 0:
                connected.set()
            elif _is_demo_mode_enabled():
                break
            if time.time() >= deadline:
                break
            time.sleep(poll_interval_sec)
    finally:
        try:
            subscriber.unregister()
        except Exception:  # pylint: disable=broad-except
            pass

    ended_at = time.time()
    with lock:
        output_uri = result["output_uri"]
        stamp = result["stamp"]

    if not output_uri:
        if _is_demo_mode_enabled():
            reason = (
                "missing_publisher"
                if not connected.is_set()
                else "no_usable_image"
            )
            logger.info(
                "Using demo placeholder image for topic=%s reason=%s",
                topic,
                reason,
            )
            return _build_demo_photo_bundle(
                output_path=output_path,
                topic=topic,
                resolved_topic_type=resolved_topic_type,
                started_at=started_at,
                ended_at=ended_at,
                reason=reason,
            )
        if not connected.is_set():
            raise RuntimeError(
                f"在 {wait_timeout_sec} 秒内没有从 topic {topic} 连接到任何发布者。"
                "请检查 ROS_MASTER_URI/ROS_IP/ROS_HOSTNAME 与网络连通性。"
            )
        raise RuntimeError(
            f"在 {wait_timeout_sec} 秒内没有从 topic {topic} 收到可用图像。"
        )

    return CaptureBundle(
        media_kind="image",
        output_uri=output_uri,
        frame_count=1,
        started_at=started_at,
        ended_at=ended_at,
        metadata={
            "topic": topic,
            "topic_type": resolved_topic_type,
            "stamp": stamp,
        },
    )


def capture_video_blocking(
    request: VisionRequest,
    run_dir: Path,
    settings: ResolvedVisionSettings,
    stop_event: threading.Event | None = None,
) -> CaptureBundle:
    _ensure_ros_dependencies()
    import cv2
    import rospy

    if request.source.kind != "ros_topic":
        return build_existing_asset_bundle(request)

    topic = request.source.topic
    resolved_topic_type = resolve_topic_type(topic, request.source.topic_type)
    duration_sec = float(request.capture.duration_sec or 0.0)
    max_duration_sec = float(request.capture.max_duration_sec or 0.0)
    if duration_sec <= 0 and stop_event is None and max_duration_sec <= 0:
        raise RuntimeError(
            "duration_sec 必须大于 0，或提供 stop_event / max_duration_sec。"
        )

    logger.info(
        "Vision capture_video start: topic=%s topic_type=%s duration_sec=%.2f max_duration_sec=%.2f %s",
        topic,
        resolved_topic_type,
        duration_sec,
        max_duration_sec,
        format_ros_env(),
    )

    _init_ros_node_if_needed(settings.ros.video_node_name)
    msg_cls, decode_image = build_ros_image_decoder(resolved_topic_type)
    subscriber_queue_size = max(1, settings.ros.subscriber_queue_size)
    poll_interval_sec = max(0.01, settings.ros.poll_interval_sec)

    frames_dir = run_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    frame_paths: list[str] = []
    lock = threading.Lock()
    connected = threading.Event()
    # ROS Image header stamps are sometimes unset (0) or duplicated.
    # Use this to make per-frame filenames unique while keeping them numeric
    # (so infer_fps_from_paths() continues to work).
    last_stamp: float | None = None
    same_stamp_count = 0

    def callback(msg) -> None:
        nonlocal last_stamp, same_stamp_count
        try:
            image = decode_image(msg)
            if image is None:
                logger.warning("Failed to decode ROS image from topic %s", topic)
                return

            stamp = None
            header = getattr(msg, "header", None)
            if header is not None:
                header_stamp = getattr(header, "stamp", None)
                if header_stamp is not None and hasattr(header_stamp, "to_sec"):
                    try:
                        stamp = float(header_stamp.to_sec())
                    except Exception:  # pylint: disable=broad-except
                        stamp = None
            if stamp is None:
                stamp = time.time()
            # Some ROS publishers leave header.stamp at 0.0; treat as invalid.
            # Also guard against non-finite stamps.
            try:
                if stamp <= 0.0 or stamp != stamp:  # NaN check via self-compare
                    stamp = time.time()
            except Exception:  # pylint: disable=broad-except
                stamp = time.time()

            with lock:
                if last_stamp is None:
                    last_stamp = stamp
                    same_stamp_count = 0
                else:
                    # If stamps are duplicated or go backwards, nudge forward by 1us
                    # to avoid overwriting the same file.
                    if abs(stamp - last_stamp) < 1e-9:
                        same_stamp_count += 1
                        stamp = last_stamp + same_stamp_count * 1e-6
                    elif stamp < last_stamp:
                        same_stamp_count = 0
                        stamp = last_stamp + 1e-6
                    else:
                        same_stamp_count = 0
                    last_stamp = stamp

            image_path = frames_dir / f"{stamp:.6f}.png"
            if cv2.imwrite(str(image_path), image):
                with lock:
                    frame_paths.append(str(image_path))
        except Exception:  # pylint: disable=broad-except
            logger.exception("Failed to capture mission frame from topic %s", topic)

    subscriber = rospy.Subscriber(
        topic,
        msg_cls,
        callback,
        queue_size=subscriber_queue_size,
    )

    started_at = time.time()
    try:
        while not rospy.is_shutdown():
            elapsed = time.time() - started_at
            if stop_event is not None and stop_event.is_set():
                break
            if duration_sec > 0 and elapsed >= duration_sec:
                break
            if max_duration_sec > 0 and elapsed >= max_duration_sec:
                break
            try:
                connections = subscriber.get_num_connections()
            except Exception:  # pylint: disable=broad-except
                connections = 0
            if connections > 0:
                connected.set()
            elif _is_demo_mode_enabled():
                break
            time.sleep(poll_interval_sec)
    finally:
        try:
            subscriber.unregister()
        except Exception:  # pylint: disable=broad-except
            pass

    ended_at = time.time()
    with lock:
        result_paths = sorted(frame_paths)

    if not result_paths:
        if _is_demo_mode_enabled():
            reason = (
                "missing_publisher"
                if not connected.is_set()
                else "no_video_frames"
            )
            logger.info(
                "Using demo placeholder video for topic=%s reason=%s",
                topic,
                reason,
            )
            return _build_demo_video_bundle(
                frames_dir=frames_dir,
                topic=topic,
                resolved_topic_type=resolved_topic_type,
                started_at=started_at,
                ended_at=ended_at,
                fps=request.capture.fps,
                reason=reason,
            )
        if not connected.is_set():
            raise RuntimeError(
                f"在 {max(duration_sec, max_duration_sec)} 秒内没有从 topic {topic} 连接到任何发布者。"
                "请检查 ROS_MASTER_URI/ROS_IP/ROS_HOSTNAME 与网络连通性。"
            )
        raise RuntimeError(
            f"在 {max(duration_sec, max_duration_sec)} 秒内没有从 topic {topic} 收到任何图像。"
        )

    return CaptureBundle(
        media_kind="video",
        frame_paths=result_paths,
        frame_count=len(result_paths),
        fps=request.capture.fps,
        started_at=started_at,
        ended_at=ended_at,
        metadata={
            "topic": topic,
            "topic_type": resolved_topic_type,
            "frames_dir": str(frames_dir),
        },
    )


def capture_request_blocking(
    request: VisionRequest,
    run_dir: Path,
    settings: ResolvedVisionSettings,
    stop_event: threading.Event | None = None,
) -> CaptureBundle:
    """Unified blocking entrypoint for the capture layer."""
    if request.source.kind == "file_asset":
        return build_existing_asset_bundle(request)
    if request.capability == "photo":
        return capture_photo_blocking(request, run_dir, settings)
    return capture_video_blocking(
        request,
        run_dir,
        settings,
        stop_event=stop_event,
    )
