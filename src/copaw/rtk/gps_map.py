from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


QUALITY_MAP = {
    0: "无效",
    1: "GPS单点定位",
    2: "DGPS差分定位",
    4: "RTK固定解",
    5: "RTK浮点解",
    6: "惯性导航",
    7: "人工输入固定值",
    8: "超宽巷解",
    9: "SBAS解",
}

QUALITY_DESCRIPTION_TO_CODE = {value: key for key, value in QUALITY_MAP.items()}
GGA_SENTENCE_PATTERN = re.compile(r"(\$(?:GN|GP)GGA,[^\r\n]+)")
TEXT_COORDINATE_PATTERN = re.compile(
    r"经度:\s*(?P<longitude>[-+]?\d+(?:\.\d+)?)\s*\|\s*纬度:\s*(?P<latitude>[-+]?\d+(?:\.\d+)?)"
)
TEXT_QUALITY_PATTERN = re.compile(r"质量:\s*(?P<quality>[^|]+)")
QUALITY_COLOR_MAP = {
    0: "#dc2626",
    1: "#2563eb",
    2: "#0ea5e9",
    4: "#16a34a",
    5: "#f59e0b",
}
DEFAULT_COLOR = "#6b7280"


@dataclass(slots=True)
class GPSPoint:
    latitude: float
    longitude: float
    quality: Optional[int] = None
    timestamp: Optional[str] = None
    source: str = "unknown"
    raw_line: str = ""

    @property
    def quality_description(self) -> str:
        if self.quality is None:
            return "未知"
        return QUALITY_MAP.get(self.quality, f"未知({self.quality})")


def _coerce_quality(value: object) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, int):
        return value

    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    return QUALITY_DESCRIPTION_TO_CODE.get(text)


def nmea_to_decimal(nmea_str: str, direction: str) -> Optional[float]:
    """将 NMEA 格式的经纬度转换为十进制度。"""
    if not nmea_str:
        return None

    try:
        integer_part = nmea_str.split(".", 1)[0]
        degree_digits = 2 if direction in {"N", "S"} else 3
        degrees = int(integer_part[:degree_digits])
        minutes = float(nmea_str[degree_digits:])
    except (IndexError, ValueError):
        return None

    decimal = degrees + (minutes / 60.0)
    if direction in {"S", "W"}:
        decimal = -decimal
    return decimal


def parse_gga_sentence(sentence: str) -> Optional[GPSPoint]:
    """从 GGA 语句中提取坐标与质量。"""
    parts = sentence.strip().split(",")
    if len(parts) < 7 or parts[0] not in {"$GNGGA", "$GPGGA"}:
        return None
    if not parts[2] or not parts[4]:
        return None

    latitude = nmea_to_decimal(parts[2], parts[3])
    longitude = nmea_to_decimal(parts[4], parts[5])
    if latitude is None or longitude is None:
        return None

    return GPSPoint(
        latitude=latitude,
        longitude=longitude,
        quality=_coerce_quality(parts[6]),
        timestamp=parts[1] or None,
        source="nmea_gga",
        raw_line=sentence.strip(),
    )


def parse_json_line(line: str) -> Optional[GPSPoint]:
    """解析 JSON Lines 中的 GGA 定位记录。"""
    try:
        payload = json.loads(line)
    except json.JSONDecodeError:
        return None

    if not isinstance(payload, dict):
        return None

    parsed_data = payload.get("parsed_data")
    if not isinstance(parsed_data, dict):
        parsed_data = {}

    sentence_type = str(payload.get("sentence_type") or parsed_data.get("message_type") or "").upper()
    raw_sentence = str(payload.get("raw_sentence") or parsed_data.get("raw_sentence") or "").strip()

    if sentence_type and sentence_type != "GGA" and not raw_sentence.startswith(("$GNGGA", "$GPGGA")):
        return None

    latitude = parsed_data.get("latitude")
    longitude = parsed_data.get("longitude")
    quality = _coerce_quality(parsed_data.get("quality"))
    timestamp = payload.get("timestamp") or parsed_data.get("utc_time")

    if latitude is not None and longitude is not None:
        try:
            return GPSPoint(
                latitude=float(latitude),
                longitude=float(longitude),
                quality=quality,
                timestamp=str(timestamp) if timestamp is not None else None,
                source="json_parsed_data",
                raw_line=line.rstrip(),
            )
        except (TypeError, ValueError):
            pass

    if raw_sentence:
        point = parse_gga_sentence(raw_sentence)
        if point is None:
            return None
        point.timestamp = str(timestamp) if timestamp is not None else point.timestamp
        point.source = "json_raw_sentence"
        point.raw_line = line.rstrip()
        return point

    return None


def parse_navigate_text_line(line: str) -> Optional[GPSPoint]:
    """解析 navigate.txt 里的中文日志格式。"""
    coordinate_match = TEXT_COORDINATE_PATTERN.search(line)
    if coordinate_match is None:
        return None

    quality_match = TEXT_QUALITY_PATTERN.search(line)
    quality = _coerce_quality(quality_match.group("quality").strip()) if quality_match else None

    return GPSPoint(
        latitude=float(coordinate_match.group("latitude")),
        longitude=float(coordinate_match.group("longitude")),
        quality=quality,
        source="navigate_text",
        raw_line=line.rstrip(),
    )


def extract_point_from_line(line: str) -> Optional[GPSPoint]:
    """从单行文本中提取定位点，兼容 JSON / 文本日志 / 原始 NMEA。"""
    stripped = line.strip()
    if not stripped:
        return None

    point = parse_json_line(stripped)
    if point is not None:
        return point

    point = parse_navigate_text_line(stripped)
    if point is not None:
        return point

    sentence_match = GGA_SENTENCE_PATTERN.search(stripped)
    if sentence_match is None:
        return None
    return parse_gga_sentence(sentence_match.group(1))


def parse_gps_file(file_path: str | Path) -> list[GPSPoint]:
    """解析轨迹文件中的所有有效定位点。"""
    points: list[GPSPoint] = []
    with Path(file_path).open("r", encoding="utf-8") as file:
        for line in file:
            point = extract_point_from_line(line)
            if point is not None:
                points.append(point)
    return points


def _quality_color(quality: Optional[int]) -> str:
    return QUALITY_COLOR_MAP.get(quality, DEFAULT_COLOR)


def _popup_html(index: int, point: GPSPoint) -> str:
    timestamp = point.timestamp or "未知"
    return (
        f"轨迹点 #{index}<br>"
        f"纬度: {point.latitude:.9f}<br>"
        f"经度: {point.longitude:.9f}<br>"
        f"质量: {point.quality_description}<br>"
        f"时间: {timestamp}<br>"
        f"来源: {point.source}"
    )


def plot_gps_trajectory(file_path: str | Path, output_file: str | Path = "trajectory_map.html") -> Path:
    """解析轨迹文件并生成 HTML 地图。"""
    try:
        import folium
    except ImportError as exc:
        raise RuntimeError("缺少 folium 依赖，无法生成轨迹地图。") from exc

    points = parse_gps_file(file_path)
    if not points:
        raise ValueError("未在文件中提取到有效的 GPS 坐标。")

    center_lat = sum(point.latitude for point in points) / len(points)
    center_lon = sum(point.longitude for point in points) / len(points)

    gps_map = folium.Map(location=[center_lat, center_lon], zoom_start=18)

    quality_four_group = folium.FeatureGroup(name="quality=4 / RTK固定解", show=True)
    other_quality_group = folium.FeatureGroup(name="其他质量", show=True)
    unknown_quality_group = folium.FeatureGroup(name="未知质量", show=True)

    for previous_point, current_point in zip(points, points[1:]):
        segment_color = _quality_color(current_point.quality)
        folium.PolyLine(
            [(previous_point.latitude, previous_point.longitude), (current_point.latitude, current_point.longitude)],
            color=segment_color,
            weight=4 if current_point.quality == 4 else 3,
            opacity=0.85,
        ).add_to(gps_map)

    for index, point in enumerate(points, start=1):
        marker = folium.CircleMarker(
            location=(point.latitude, point.longitude),
            radius=5 if point.quality == 4 else 4,
            color=_quality_color(point.quality),
            fill=True,
            fill_color=_quality_color(point.quality),
            fill_opacity=0.95,
            popup=folium.Popup(_popup_html(index, point), max_width=280),
        )
        if point.quality == 4:
            marker.add_to(quality_four_group)
        elif point.quality is None:
            marker.add_to(unknown_quality_group)
        else:
            marker.add_to(other_quality_group)

    quality_four_group.add_to(gps_map)
    other_quality_group.add_to(gps_map)
    unknown_quality_group.add_to(gps_map)

    folium.Marker(
        (points[0].latitude, points[0].longitude),
        popup="起点",
        icon=folium.Icon(color="green", icon="play"),
    ).add_to(gps_map)
    folium.Marker(
        (points[-1].latitude, points[-1].longitude),
        popup="终点",
        icon=folium.Icon(color="red", icon="stop"),
    ).add_to(gps_map)

    quality_counter = Counter(point.quality for point in points)
    legend_html = f"""
    <div style="
        position: fixed;
        bottom: 40px;
        left: 40px;
        z-index: 9999;
        background: white;
        border: 1px solid #d1d5db;
        border-radius: 8px;
        padding: 10px 12px;
        font-size: 13px;
        box-shadow: 0 2px 8px rgba(15, 23, 42, 0.15);
    ">
      <div style="font-weight: 600; margin-bottom: 6px;">质量图例</div>
      <div><span style="color: #16a34a;">●</span> quality=4 / RTK固定解 ({quality_counter.get(4, 0)})</div>
      <div><span style="color: #f59e0b;">●</span> 其他已知质量 ({sum(count for quality, count in quality_counter.items() if quality not in {None, 4})})</div>
      <div><span style="color: #6b7280;">●</span> 未知质量 ({quality_counter.get(None, 0)})</div>
    </div>
    """
    gps_map.get_root().html.add_child(folium.Element(legend_html))
    folium.LayerControl(collapsed=False).add_to(gps_map)

    output_path = Path(output_file)
    gps_map.save(str(output_path))

    print(f"解析成功！共提取了 {len(points)} 个轨迹点。")
    for quality, count in sorted(quality_counter.items(), key=lambda item: (-1 if item[0] is None else item[0])):
        label = "未知" if quality is None else QUALITY_MAP.get(quality, f"未知({quality})")
        print(f"- {label}: {count} 个点")
    print(f"轨迹地图已生成：{output_path}")
    return output_path


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="解析 RTK 轨迹文本并生成 HTML 地图。")
    parser.add_argument(
        "file_path",
        nargs="?",
        default="data/rtk/navigate.txt",
        help="输入轨迹文件路径，支持 JSON Lines、原始 NMEA 和 navigate.txt 文本格式。",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="trajectory_map.html",
        help="输出 HTML 文件路径。",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    plot_gps_trajectory(args.file_path, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
