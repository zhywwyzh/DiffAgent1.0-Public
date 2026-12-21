
# -*- coding: utf-8 -*-
"""Media-layer helpers for the refactored vision subsystem."""
from __future__ import annotations

import base64
import json
import logging
import mimetypes
import statistics
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import CaptureBundle, MediaAsset, VisionRequest
from .settings import ResolvedVisionSettings

logger = logging.getLogger(__name__)


def prepare_run_dir(save_dir: str) -> Path:
    base_dir = Path(save_dir).expanduser().resolve()
    run_dir = base_dir / f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def ensure_filename_suffix(filename: str, default_suffix: str) -> str:
    name = (filename or "").strip()
    if not name:
        name = f"asset{default_suffix}"
    if Path(name).suffix:
        return name
    return f"{name}{default_suffix}"


def resolve_output_path(
    save_dir: str,
    file_name: str,
    *,
    default_suffix: str,
    fallback_dir: Path,
) -> Path:
    base_dir = Path(save_dir).expanduser().resolve() if save_dir else fallback_dir
    base_dir.mkdir(parents=True, exist_ok=True)
    return base_dir / ensure_filename_suffix(file_name, default_suffix)


def normalize_file_url(path_or_url: str) -> str:
    if not path_or_url.startswith("file://"):
        return path_or_url

    parsed = urllib.parse.urlparse(path_or_url)
    if parsed.scheme != "file":
        return path_or_url

    if parsed.netloc:
        path = f"//{parsed.netloc}{parsed.path}"
    else:
        path = parsed.path
    return urllib.request.url2pathname(path)


def infer_fps_from_paths(image_paths: list[str], fallback: float = 10.0) -> float:
    stamps: list[float] = []
    for path in image_paths:
        try:
            stamps.append(float(Path(path).stem))
        except Exception:  # pylint: disable=broad-except
            continue

    if len(stamps) < 2:
        return fallback

    deltas = [b - a for a, b in zip(stamps, stamps[1:]) if b > a]
    if not deltas:
        return fallback

    median_delta = statistics.median(deltas)
    if median_delta <= 0:
        return fallback

    fps = 1.0 / median_delta
    return max(1.0, min(60.0, fps))


def images_to_video(
    image_paths: list[str],
    output_path: str,
    fps: float | None = None,
) -> dict[str, Any]:
    try:
        import cv2
    except Exception as exc:  # pylint: disable=broad-except
        raise RuntimeError("无法导入 cv2，请确认已安装 python3-opencv。") from exc

    if not image_paths:
        raise RuntimeError("没有可用于合成视频的图片。")

    sorted_paths = sorted(image_paths)
    first = cv2.imread(sorted_paths[0])
    if first is None:
        raise RuntimeError(f"无法读取首帧图像: {sorted_paths[0]}")

    height, width = first.shape[:2]
    actual_fps = fps if fps and fps > 0 else infer_fps_from_paths(sorted_paths)

    output = Path(output_path).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    writer = cv2.VideoWriter(
        str(output),
        cv2.VideoWriter_fourcc(*"mp4v"),
        actual_fps,
        (width, height),
    )
    if not writer.isOpened():
        raise RuntimeError(f"无法创建视频文件: {output}")

    frame_count = 0
    try:
        for image_path in sorted_paths:
            frame = cv2.imread(image_path)
            if frame is None:
                logger.warning("跳过无法读取的图像: %s", image_path)
                continue

            if frame.shape[:2] != (height, width):
                frame = cv2.resize(frame, (width, height))

            writer.write(frame)
            frame_count += 1
    finally:
        writer.release()

    if frame_count <= 0:
        raise RuntimeError("视频合成失败：没有有效帧被写入。")

    return {
        "video_path": str(output),
        "fps": actual_fps,
        "frame_count": frame_count,
    }


def guess_mime(path_or_url: str, default_mime: str) -> str:
    normalized = normalize_file_url(path_or_url)
    mime = mimetypes.guess_type(normalized)[0]
    return mime or default_mime


def to_data_url(
    path_or_url: str,
    max_file_size_mb: int,
    default_mime: str,
) -> str:
    if path_or_url.startswith(("http://", "https://", "data:")):
        return path_or_url

    normalized = normalize_file_url(path_or_url)
    path = Path(normalized).expanduser().resolve()
    if not path.exists() or not path.is_file():
        raise RuntimeError(f"文件不存在: {path}")

    size_mb = path.stat().st_size / (1024 * 1024)
    if size_mb > max_file_size_mb:
        raise RuntimeError(
            f"文件过大（{size_mb:.1f}MB），请限制到 {max_file_size_mb}MB 内，"
            "或者改成可访问的 URL。"
        )

    mime = guess_mime(path.name, default_mime)
    b64 = base64.b64encode(path.read_bytes()).decode("utf-8")
    return f"data:{mime};base64,{b64}"


def assemble_media_asset(
    bundle: CaptureBundle,
    request: VisionRequest,
    run_dir: Path,
    settings: ResolvedVisionSettings,
) -> MediaAsset:
    """Normalize capture output into a stable media object."""
    if bundle.media_kind == "image":
        output_uri = bundle.output_uri
        if not output_uri:
            raise RuntimeError("图片采集结果为空。")
        return MediaAsset(
            kind="image",
            uri=output_uri,
            mime_type=guess_mime(output_uri, "image/png"),
            frame_count=1,
        )

    if bundle.output_uri:
        return MediaAsset(
            kind="video",
            uri=bundle.output_uri,
            mime_type=guess_mime(bundle.output_uri, "video/mp4"),
            frame_count=bundle.frame_count or None,
            fps=bundle.fps,
        )

    output_path = resolve_output_path(
        request.capture.save_dir,
        request.capture.file_name,
        default_suffix=".mp4",
        fallback_dir=run_dir,
    )
    fps = bundle.fps if bundle.fps and bundle.fps > 0 else None
    video_meta = images_to_video(
        bundle.frame_paths,
        str(output_path),
        fps=fps,
    )
    return MediaAsset(
        kind="video",
        uri=video_meta["video_path"],
        mime_type=guess_mime(video_meta["video_path"], "video/mp4"),
        frame_count=video_meta["frame_count"],
        fps=video_meta["fps"],
    )


def write_manifest(
    run_dir: Path,
    payload: dict[str, Any],
) -> str:
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return str(manifest_path)
