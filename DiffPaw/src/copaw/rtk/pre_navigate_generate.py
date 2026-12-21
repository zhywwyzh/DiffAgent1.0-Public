#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将 NMEA 度分坐标点转换为预导航 waypoint 文本。"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Sequence

_EARTH_RADIUS_M = 6371000.0


def haversine_distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """计算两点间球面距离。"""
    lat1_rad = math.radians(lat1)
    lng1_rad = math.radians(lng1)
    lat2_rad = math.radians(lat2)
    lng2_rad = math.radians(lng2)
    dlat = lat2_rad - lat1_rad
    dlng = lng2_rad - lng1_rad
    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlng / 2.0) ** 2
    )
    c = 2.0 * math.asin(min(1.0, math.sqrt(a)))
    return _EARTH_RADIUS_M * c


def bearing_deg(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """计算与 task_id=3 一致的逆时针 bearing 角。"""
    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    dlng_rad = math.radians(lng2 - lng1)
    y = math.sin(dlng_rad) * math.cos(lat2_rad)
    x = (
        math.cos(lat1_rad) * math.sin(lat2_rad)
        - math.sin(lat1_rad) * math.cos(lat2_rad) * math.cos(dlng_rad)
    )
    bearing_clockwise = math.degrees(math.atan2(y, x))
    return (360.0 - bearing_clockwise) % 360.0


def nmea_to_decimal_degrees(value: float, axis: str) -> float:
    """将标准 NMEA 度分格式转换为十进制度数。"""
    axis_normalized = str(axis or "").strip().lower()
    if axis_normalized not in {"lat", "lng"}:
        raise ValueError(f"不支持的坐标轴: {axis}")

    raw = float(value)
    sign = -1.0 if raw < 0 else 1.0
    abs_value = abs(raw)
    degrees = int(abs_value // 100.0)
    minutes = abs_value - degrees * 100.0
    if minutes < 0.0 or minutes >= 60.0:
        raise ValueError(f"{axis} 的 NMEA 度分值非法: {value}")
    return sign * (degrees + minutes / 60.0)


def generate_waypoint_lines(points: Sequence[tuple[float, float]]) -> list[str]:
    """根据坐标点生成文本行。支持单点显示。"""
    if not points:
        return []

    # 如果只有一个点，只输出位置
    if len(points) == 1:
        lat, lng = points[0]
        return [f"position=[{lng:.6f}, {lat:.6f}] | INFO: Only one point provided."]

    lines: list[str] = []
    # 正常处理多个点之间的连线
    for current, nxt in zip(points[:-1], points[1:]):
        lat, lng = current
        next_lat, next_lng = nxt
        bearing = bearing_deg(lat, lng, next_lat, next_lng)
        distance = haversine_distance_m(lat, lng, next_lat, next_lng)
        lines.append(
            f"position=[{lng:.6f}, {lat:.6f}] | bearing={bearing:.2f} | distance={distance:.2f}",
        )
    
    # 可选：如果你想让最后一点也显示出来（虽然它没有下一个点可去）
    # last_lat, last_lng = points[-1]
    # lines.append(f"position=[{last_lng:.6f}, {last_lat:.6f}] | destination=True")
    
    return lines

def parse_nmea_points(points_payload: object) -> list[tuple[float, float]]:
    """解析 [[lat_nmea, lng_nmea], ...] 输入。允许 1 个点。"""
    if not isinstance(points_payload, list) or len(points_payload) < 1:
        raise ValueError("points 数组不能为空")

    points: list[tuple[float, float]] = []
    for index, item in enumerate(points_payload):
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError(f"points[{index}] 必须是 [lat_nmea, lng_nmea]")
        lat = nmea_to_decimal_degrees(float(item[0]), "lat")
        lng = nmea_to_decimal_degrees(float(item[1]), "lng")
        points.append((lat, lng))
    return points


def load_points_payload(raw_points: str | None, file_path: str | None) -> object:
    """从命令行 JSON 字符串或文件中读取坐标点。"""
    if raw_points:
        return json.loads(raw_points)
    if file_path:
        payload_path = Path(file_path)
        return json.loads(payload_path.read_text(encoding="utf-8"))
    raise ValueError("请通过 --points 或 --file 提供输入")


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="将 NMEA 度分坐标点转换为 CoPaw 预导航 waypoint 文本。",
    )
    parser.add_argument(
        "--points",
        help="JSON 字符串，格式为 [[lat_nmea, lng_nmea], ...]",
    )
    parser.add_argument(
        "--file",
        help="包含上述 JSON 数组的文件路径",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_argument_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    payload = load_points_payload(args.points, args.file)
    points = parse_nmea_points(payload)
    for line in generate_waypoint_lines(points):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
