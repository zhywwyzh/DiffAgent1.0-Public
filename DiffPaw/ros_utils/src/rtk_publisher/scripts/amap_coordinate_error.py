#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""高德地图坐标误差计算脚本。

输入地球系(WGS84)经纬度和目标地点名称后，脚本会：
1. 解析输入坐标，支持十进制度数和 NMEA 度分格式
2. 调用高德坐标转换 API 将输入坐标转换到火星系(GCJ-02)
3. 调用高德地图周边搜索 API 查询目标地点坐标
4. 计算两点误差距离（米）
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

A = 6378245.0
EE = 0.00669342162296594323
AMAP_AROUND_SEARCH_URL = "https://restapi.amap.com/v3/place/around"
AMAP_COORDINATE_CONVERT_URL = "https://restapi.amap.com/v3/assistant/coordinate/convert"
AMAP_WALKING_URL = "https://restapi.amap.com/v3/direction/walking"


def _get_local_env(key: str, default: str = "") -> str:
    val = os.environ.get(key)
    if val:
        return val
    current = os.path.dirname(os.path.abspath(__file__))
    while True:
        candidate = os.path.join(current, ".env")
        if os.path.isfile(candidate):
            try:
                with open(candidate, "r", encoding="utf-8") as f:
                    for raw_line in f:
                        line = raw_line.strip()
                        if not line or line.startswith("#") or "=" not in line:
                            continue
                        k, v = line.split("=", 1)
                        if k.strip() == key:
                            return v.strip().strip('"').strip("'")
            except OSError:
                pass
            break
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return default


def amap_coordinate_convert(
    api_key: str,
    latitude: float,
    longitude: float,
    coordsys: str,
    timeout: float,
) -> tuple[float, float]:
    params = {
        "key": api_key,
        "locations": f"{longitude:.8f},{latitude:.8f}",
        "coordsys": coordsys,
        "output": "json",
    }

    url = f"{AMAP_COORDINATE_CONVERT_URL}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": "python-urllib/3"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read().decode("utf-8")

    data = json.loads(payload)
    status = str(data.get("status", ""))
    info = str(data.get("info", ""))
    infocode = str(data.get("infocode", ""))
    locations = str(data.get("locations", "")).strip()
    if status != "1" or not locations:
        raise ValueError(
            f"高德坐标转换失败: info={info}, infocode={infocode}, locations={locations}"
        )

    first_location = locations.split(";", maxsplit=1)[0]
    lon_str, lat_str = first_location.split(",", maxsplit=1)
    return float(lat_str), float(lon_str)



def haversine_distance_m(
    latitude1: float,
    longitude1: float,
    latitude2: float,
    longitude2: float,
) -> float:
    radius_m = 6371000.0
    lat1_rad = math.radians(latitude1)
    lat2_rad = math.radians(latitude2)
    delta_lat = math.radians(latitude2 - latitude1)
    delta_lon = math.radians(longitude2 - longitude1)
    value = (
        math.sin(delta_lat / 2.0) ** 2
        + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(delta_lon / 2.0) ** 2
    )
    return 2.0 * radius_m * math.asin(math.sqrt(value))


def bearing_deg(
    latitude1: float,
    longitude1: float,
    latitude2: float,
    longitude2: float,
) -> float:
    phi1 = math.radians(latitude1)
    phi2 = math.radians(latitude2)
    delta_lon = math.radians(longitude2 - longitude1)
    y = math.sin(delta_lon) * math.cos(phi2)
    x = (
        math.cos(phi1) * math.sin(phi2)
        - math.sin(phi1) * math.cos(phi2) * math.cos(delta_lon)
    )
    bearing = math.degrees(math.atan2(y, x))
    return (bearing + 360.0) % 360.0


def decimal_degrees_to_gcj02_input(value: float, axis: str) -> tuple[float, str]:
    limit = 90.0 if axis == "lat" else 180.0
    if abs(value) > limit:
        raise ValueError(
            f"{axis}={value} 超出十进制度数范围，请检查输入，或使用 --{axis}-format nmea。"
        )
    return value, "decimal"


def nmea_to_decimal_degrees(value: float, axis: str) -> float:
    """将NMEA度分格式转换为十进制度数

    NMEA格式说明:
    - 纬度: DDMM.MMMM (前2位是度，后面是分)
    - 经度: DDDMM.MMMM (前3位是度，后面是分)

    例如:
    - 3316.44019 → 33度16.44019分 → 33.274003度
    - 10957.59990 → 109度57.59990分 → 109.959998度
    """
    abs_value = abs(value)
    degree_digits = 2 if axis == "lat" else 3

    # 提取度数部分
    if axis == "lat":
        degrees = int(abs_value / 100)  # 前2位是度
    else:
        degrees = int(abs_value / 100)  # 前3位是度

    # 提取分钟部分
    minutes = abs_value - degrees * 100

    if axis == "lat" and degrees > 90:
        raise ValueError(f"纬度 NMEA 度分格式非法: {value}")
    if axis == "lon" and degrees > 180:
        raise ValueError(f"经度 NMEA 度分格式非法: {value}")
    if minutes >= 60:
        raise ValueError(f"{axis} 的 NMEA 分钟部分非法(>=60): {value}")

    decimal = degrees + minutes / 60.0
    return -decimal if value < 0 else decimal


def auto_parse_coordinate(value: float, axis: str) -> tuple[float, str]:
    limit = 90.0 if axis == "lat" else 180.0
    if abs(value) <= limit:
        return value, "decimal"

    if axis == "lat" and 1000.0 <= abs(value) < 10000.0:
        return nmea_to_decimal_degrees(value, axis), "nmea"
    if axis == "lon" and 10000.0 <= abs(value) < 100000.0:
        return nmea_to_decimal_degrees(value, axis), "nmea"

    raise ValueError(
        f"{axis}={value} 既不像十进制度数，也不像常见 NMEA 度分格式。"
    )


def parse_coordinate(value: float, axis: str, fmt: str) -> tuple[float, str]:
    if fmt == "decimal":
        return decimal_degrees_to_gcj02_input(value, axis)
    if fmt == "nmea":
        return nmea_to_decimal_degrees(value, axis), "nmea"
    return auto_parse_coordinate(value, axis)


def validate_decimal_coordinates(latitude: float, longitude: float) -> None:
    if not -90.0 <= latitude <= 90.0:
        raise ValueError(f"纬度超出范围: {latitude}")
    if not -180.0 <= longitude <= 180.0:
        raise ValueError(f"经度超出范围: {longitude}")


def amap_text_search(
    api_key: str,
    keywords: str,
    timeout: float,
) -> dict[str, object]:
    """全局POI文本搜索"""
    params = {
        "key": api_key,
        "keywords": keywords,
        "citylimit": "false",  # 全国搜索
        "extensions": "base",
    }

    url = f"https://restapi.amap.com/v3/place/text?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": "python-urllib/3"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read().decode("utf-8")
    return json.loads(payload)


def amap_around_search(
    api_key: str,
    keywords: str,
    center_lat: float,
    center_lon: float,
    radius: int,
    page_size: int,
    timeout: float,
) -> dict[str, object]:
    """周边POI搜索"""
    params = {
        "key": api_key,
        "keywords": keywords,
        "location": f"{center_lon:.8f},{center_lat:.8f}",
        "radius": str(radius),
        "offset": str(page_size),
        "page": "1",
        "extensions": "base",
        "sortrule": "distance",
    }

    url = f"{AMAP_AROUND_SEARCH_URL}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": "python-urllib/3"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read().decode("utf-8")
    return json.loads(payload)


def amap_walking_route(
    api_key: str,
    origin_lat: float,
    origin_lon: float,
    destination_lat: float,
    destination_lon: float,
    timeout: float,
) -> dict[str, object]:
    """步行路径规划"""
    params = {
        "key": api_key,
        "origin": f"{origin_lon:.8f},{origin_lat:.8f}",
        "destination": f"{destination_lon:.8f},{destination_lat:.8f}",
        "output": "json",
    }

    url = f"{AMAP_WALKING_URL}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": "python-urllib/3"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read().decode("utf-8")
    return json.loads(payload)


def parse_poi_location(location: str) -> tuple[float, float]:
    longitude_str, latitude_str = location.split(",", maxsplit=1)
    return float(latitude_str), float(longitude_str)


def format_poi_distance(distance_value: object, search_mode: str) -> str:
    """格式化POI距离字段。

    高德 text 搜索接口通常会返回 `distance: []`，并不表示真实距离。
    只有 around 搜索时该字段才有意义。
    """
    if search_mode != "around":
        return "N/A(text_search无距离字段)"

    if distance_value in ("", None, [], ()):
        return "N/A"

    return str(distance_value)


def format_duration_text(duration_seconds: int) -> str:
    hours, remainder = divmod(duration_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    parts: list[str] = []
    if hours:
        parts.append(f"{hours}小时")
    if minutes:
        parts.append(f"{minutes}分钟")
    if seconds or not parts:
        parts.append(f"{seconds}秒")
    return "".join(parts)


def extract_walking_summary(walking_response: dict[str, object]) -> dict[str, object]:
    status = str(walking_response.get("status", ""))
    info = str(walking_response.get("info", ""))
    infocode = str(walking_response.get("infocode", ""))
    if status != "1":
        raise ValueError(f"高德步行导航失败: info={info}, infocode={infocode}")

    route = walking_response.get("route", {})
    if not isinstance(route, dict):
        raise ValueError("高德步行导航返回缺少 route 字段")

    paths = route.get("paths", [])
    if not isinstance(paths, list) or not paths:
        raise ValueError("高德步行导航未返回可用路径")

    path = paths[0]
    if not isinstance(path, dict):
        raise ValueError("高德步行导航路径格式异常")

    steps = path.get("steps", [])
    if not isinstance(steps, list):
        steps = []

    summary_steps: list[dict[str, object]] = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        summary_steps.append(
            {
                "instruction": str(step.get("instruction", "")),
                "distance": str(step.get("distance", "")),
                "duration": str(step.get("duration", "")),
                "road": step.get("road", ""),
                "orientation": step.get("orientation", ""),
                "action": step.get("action", ""),
                "assistant_action": step.get("assistant_action", ""),
            }
        )

    return {
        "distance": str(path.get("distance", "")),
        "duration": str(path.get("duration", "")),
        "steps": summary_steps,
        "origin": str(route.get("origin", "")),
        "destination": str(route.get("destination", "")),
    }


def parse_amap_polyline(polyline: object) -> list[tuple[float, float]]:
    if not polyline:
        return []

    points: list[tuple[float, float]] = []
    for chunk in str(polyline).split(";"):
        item = chunk.strip()
        if not item or "," not in item:
            continue
        lon_str, lat_str = item.split(",", maxsplit=1)
        try:
            points.append((float(lon_str), float(lat_str)))
        except ValueError:
            continue
    return points


def dedupe_consecutive_points(
    points: list[tuple[float, float]],
    tolerance: float = 1e-9,
) -> list[tuple[float, float]]:
    deduped: list[tuple[float, float]] = []
    for point in points:
        if not deduped:
            deduped.append(point)
            continue
        prev_lon, prev_lat = deduped[-1]
        lon, lat = point
        if abs(prev_lon - lon) <= tolerance and abs(prev_lat - lat) <= tolerance:
            continue
        deduped.append(point)
    return deduped


def convert_walking_response_to_ros_waypoints(
    walking_response: dict[str, object],
) -> dict[str, object]:
    status = str(walking_response.get("status", ""))
    info = str(walking_response.get("info", ""))
    infocode = str(walking_response.get("infocode", ""))
    if status != "1":
        raise ValueError(f"高德步行导航失败: info={info}, infocode={infocode}")

    route = walking_response.get("route", {})
    if not isinstance(route, dict):
        raise ValueError("高德步行导航返回缺少 route 字段")

    paths = route.get("paths", [])
    if not isinstance(paths, list) or not paths:
        raise ValueError("高德步行导航未返回可用路径")

    path = paths[0]
    if not isinstance(path, dict):
        raise ValueError("高德步行导航路径格式异常")

    steps = path.get("steps", [])
    route_points: list[tuple[float, float]] = []
    if isinstance(steps, list):
        for step in steps:
            if not isinstance(step, dict):
                continue
            route_points.extend(parse_amap_polyline(step.get("polyline")))

    route_points = dedupe_consecutive_points(route_points)

    if not route_points:
        origin_str = str(route.get("origin", ""))
        destination_str = str(route.get("destination", ""))
        fallback_points: list[tuple[float, float]] = []
        fallback_points.extend(parse_amap_polyline(origin_str))
        fallback_points.extend(parse_amap_polyline(destination_str))
        route_points = dedupe_consecutive_points(fallback_points)

    if not route_points:
        raise ValueError("无法从高德步行导航结果中提取路径点")

    ros_waypoints: list[dict[str, object]] = []
    for index, (lng, lat) in enumerate(route_points):
        if index < len(route_points) - 1:
            next_lng, next_lat = route_points[index + 1]
            distance = haversine_distance_m(lat, lng, next_lat, next_lng)
            bearing = bearing_deg(lat, lng, next_lat, next_lng)
        else:
            distance = 0.0
            bearing = 0.0

        ros_waypoints.append(
            {
                "position": [round(lng, 6), round(lat, 6)],
                "bearing": round(bearing, 2),
                "distance": round(distance, 2),
            }
        )

    try:
        total_distance = float(path.get("distance", 0.0))
    except (TypeError, ValueError):
        total_distance = sum(float(item["distance"]) for item in ros_waypoints)

    return {
        "type": "navigation",
        "waypoints": ros_waypoints,
        "total_distance": round(total_distance, 2),
        "total_waypoints": len(ros_waypoints),
        "origin": str(route.get("origin", "")),
        "destination": str(route.get("destination", "")),
    }


def convert_walking_response_to_ros_prompt(walking_response: dict[str, object]) -> str:
    payload = convert_walking_response_to_ros_waypoints(walking_response)
    return json.dumps(payload["waypoints"], ensure_ascii=False)


def convert_walking_response_to_step_aligned_waypoints(
    walking_response: dict[str, object],
) -> dict[str, object]:
    """生成与步行步骤一一对应的途径点对照视图。

    这里的输出是为了方便人工比对“步行步骤”和“路径点”：
    - 每个 waypoint 对应一个 walking step
    - position 取该 step 的起点
    - bearing 按该 step 的起点->终点方向计算
    - distance 直接使用该 step 的步行距离

    注意：
    这不是 CoPaw 当前真实下发的 task_id=3 payload。
    真实 payload 仍然使用完整路径点/几何点。
    """
    status = str(walking_response.get("status", ""))
    info = str(walking_response.get("info", ""))
    infocode = str(walking_response.get("infocode", ""))
    if status != "1":
        raise ValueError(f"高德步行导航失败: info={info}, infocode={infocode}")

    route = walking_response.get("route", {})
    if not isinstance(route, dict):
        raise ValueError("高德步行导航返回缺少 route 字段")

    paths = route.get("paths", [])
    if not isinstance(paths, list) or not paths:
        raise ValueError("高德步行导航未返回可用路径")

    path = paths[0]
    if not isinstance(path, dict):
        raise ValueError("高德步行导航路径格式异常")

    steps = path.get("steps", [])
    if not isinstance(steps, list) or not steps:
        raise ValueError("高德步行导航未返回可用步骤")

    aligned_waypoints: list[dict[str, object]] = []
    for step in steps:
        if not isinstance(step, dict):
            continue

        points = parse_amap_polyline(step.get("polyline"))
        if not points:
            continue

        start_lng, start_lat = points[0]
        end_lng, end_lat = points[-1]
        if len(points) >= 2:
            step_bearing = bearing_deg(start_lat, start_lng, end_lat, end_lng)
        else:
            step_bearing = 0.0

        try:
            step_distance = float(step.get("distance", 0.0))
        except (TypeError, ValueError):
            step_distance = 0.0

        aligned_waypoints.append(
            {
                "position": [round(start_lng, 6), round(start_lat, 6)],
                "bearing": round(step_bearing, 2),
                "distance": round(step_distance, 2),
                "instruction": str(step.get("instruction", "")),
                "road": step.get("road", ""),
                "action": step.get("action", ""),
            }
        )

    try:
        total_distance = float(path.get("distance", 0.0))
    except (TypeError, ValueError):
        total_distance = sum(float(item["distance"]) for item in aligned_waypoints)

    return {
        "type": "navigation_step_aligned",
        "waypoints": aligned_waypoints,
        "total_distance": round(total_distance, 2),
        "total_waypoints": len(aligned_waypoints),
        "origin": str(route.get("origin", "")),
        "destination": str(route.get("destination", "")),
    }


def parse_coordinate_list(coord_str: str) -> tuple[float, float]:
    """解析坐标列表字符串，格式: [纬度, 经度]"""
    coord_str = coord_str.strip()
    if not coord_str.startswith('[') or not coord_str.endswith(']'):
        raise ValueError("坐标格式错误，应为 [纬度, 经度]")

    coord_str = coord_str[1:-1]  # 去掉方括号
    parts = [p.strip() for p in coord_str.split(',')]
    if len(parts) != 2:
        raise ValueError("坐标格式错误，应包含两个值: [纬度, 经度]")

    try:
        lat = float(parts[0])
        lon = float(parts[1])
        return lat, lon
    except ValueError as e:
        raise ValueError(f"坐标解析失败: {e}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="输入 WGS84 坐标和目标地点名称，基于高德周边搜索计算与目标点之间的误差（米）。",
        epilog="""
示例用法:
  # 输入度分格式坐标（NMEA格式）
  python3 %(prog)s --coord "[3316.44019, 10957.59990]" --target "西安钟楼"

  # 输入十进制度数格式
  python3 %(prog)s --coord "[33.274003, 109.959998]" --target "西安钟楼"

  # 指定坐标格式
  python3 %(prog)s --coord "[3316.44019, 10957.59990]" --target "西安钟楼" --format nmea
        """,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--coord",
        type=str,
        required=True,
        help="输入坐标，格式: [纬度, 经度]，支持度分格式(NMEA)或十进制度数",
    )
    parser.add_argument(
        "--format",
        choices=["auto", "decimal", "nmea"],
        default="nmea",
        help="坐标格式，默认 nmea (度分格式)，可选 decimal (十进制度数) 或 auto (自动识别)",
    )
    parser.add_argument("--target", required=True, help="目标地点名称，例如 '西安钟楼'")
    parser.add_argument("--search-mode", choices=["around", "text"], default="around", help="搜索模式: around(周边搜索) 或 text(全局搜索)，默认text")
    parser.add_argument("--no-transform", action="store_true", help="不执行坐标转换 API，直接用解析后的坐标查询和计算")
    parser.add_argument("--coordsys", choices=["gps", "mapbar", "baidu"], default="gps", help="输入坐标系，默认 gps(WGS84)")
    parser.add_argument("--api-key", default=_get_local_env("AMAP_KEY"), help="高德 Web API Key，默认读取环境变量或本地 .env 中的 AMAP_KEY")
    parser.add_argument("--radius", type=int, default=3000, help="周边搜索半径，单位米，默认 3000")
    parser.add_argument("--page-size", type=int, default=5, help="周边搜索返回条数，默认 5")
    parser.add_argument("--walking-steps-limit", type=int, default=10, help="步行导航最多输出多少条步骤，默认 10")
    parser.add_argument("--timeout", type=float, default=10.0, help="HTTP 超时秒数，默认 10")
    parser.add_argument(
        "--result-index",
        type=int,
        default=0,
        help="选择第几个搜索结果，默认 0 表示第一个",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()

    # 解析坐标列表
    try:
        raw_lat, raw_lon = parse_coordinate_list(args.coord)
    except ValueError as exc:
        print(f"坐标列表解析失败: {exc}", file=sys.stderr)
        print("正确格式示例: --coord \"[3316.44019, 10957.59990]\"", file=sys.stderr)
        return 1

    # 根据格式解析坐标
    try:
        input_lat, lat_format_used = parse_coordinate(raw_lat, "lat", args.format)
        input_lon, lon_format_used = parse_coordinate(raw_lon, "lon", args.format)
        validate_decimal_coordinates(input_lat, input_lon)
    except ValueError as exc:
        print(f"坐标解析失败: {exc}", file=sys.stderr)
        return 1

    transform_enabled = not args.no_transform
    if transform_enabled:
        try:
            query_lat, query_lon = amap_coordinate_convert(
                api_key=args.api_key,
                latitude=input_lat,
                longitude=input_lon,
                coordsys=args.coordsys,
                timeout=args.timeout,
            )
        except urllib.error.HTTPError as exc:
            print(f"调用高德坐标转换 API 失败，HTTP {exc.code}: {exc.reason}", file=sys.stderr)
            return 1
        except urllib.error.URLError as exc:
            print(f"调用高德坐标转换 API 失败，网络错误: {exc}", file=sys.stderr)
            return 1
        except json.JSONDecodeError as exc:
            print(f"高德坐标转换 API 返回的 JSON 解析失败: {exc}", file=sys.stderr)
            return 1
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
    else:
        query_lat, query_lon = input_lat, input_lon

    # 根据搜索模式选择API
    try:
        if args.search_mode == "text":
            # 全局文本搜索
            response = amap_text_search(
                api_key=args.api_key,
                keywords=args.target,
                timeout=args.timeout,
            )
        else:
            # 周边搜索
            response = amap_around_search(
                api_key=args.api_key,
                keywords=args.target,
                center_lat=query_lat,
                center_lon=query_lon,
                radius=args.radius,
                page_size=args.page_size,
                timeout=args.timeout,
            )
    except urllib.error.HTTPError as exc:
        print(f"调用高德 API 失败，HTTP {exc.code}: {exc.reason}", file=sys.stderr)
        return 1
    except urllib.error.URLError as exc:
        print(f"调用高德 API 失败，网络错误: {exc}", file=sys.stderr)
        return 1
    except json.JSONDecodeError as exc:
        print(f"高德 API 返回的 JSON 解析失败: {exc}", file=sys.stderr)
        return 1

    status = str(response.get("status", ""))
    info = str(response.get("info", ""))
    infocode = str(response.get("infocode", ""))
    pois = response.get("pois", [])
    if status != "1":
        print(f"高德 API 返回失败: info={info}, infocode={infocode}", file=sys.stderr)
        return 1
    if not isinstance(pois, list) or not pois:
        print("未检索到目标地点，请调整 target 或增大 --radius。", file=sys.stderr)
        return 1
    if args.result_index < 0 or args.result_index >= len(pois):
        print(
            f"result-index 超出范围，当前共有 {len(pois)} 条结果。",
            file=sys.stderr,
        )
        return 1

    poi = pois[args.result_index]
    location = poi.get("location")
    if not location:
        print("目标 POI 缺少 location 字段，无法计算误差。", file=sys.stderr)
        return 1

    target_lat, target_lon = parse_poi_location(str(location))
    error_m = haversine_distance_m(query_lat, query_lon, target_lat, target_lon)
    amap_distance = format_poi_distance(poi.get("distance", ""), args.search_mode)

    walking_response: dict[str, object] | None = None
    walking_summary: dict[str, object] | None = None
    walking_error: str | None = None
    step_aligned_payload: dict[str, object] | None = None
    step_aligned_error: str | None = None
    ros_navigation_payload: dict[str, object] | None = None
    ros_navigation_prompt: str | None = None
    ros_navigation_error: str | None = None
    try:
        walking_response = amap_walking_route(
            api_key=args.api_key,
            origin_lat=query_lat,
            origin_lon=query_lon,
            destination_lat=target_lat,
            destination_lon=target_lon,
            timeout=args.timeout,
        )
        walking_summary = extract_walking_summary(walking_response)
    except urllib.error.HTTPError as exc:
        walking_error = f"调用高德步行导航 API 失败，HTTP {exc.code}: {exc.reason}"
    except urllib.error.URLError as exc:
        walking_error = f"调用高德步行导航 API 失败，网络错误: {exc}"
    except json.JSONDecodeError as exc:
        walking_error = f"高德步行导航 API 返回的 JSON 解析失败: {exc}"
    except ValueError as exc:
        walking_error = str(exc)

    if walking_response is not None:
        try:
            step_aligned_payload = convert_walking_response_to_step_aligned_waypoints(
                walking_response
            )
        except ValueError as exc:
            step_aligned_error = str(exc)

        try:
            ros_navigation_payload = convert_walking_response_to_ros_waypoints(walking_response)
            ros_navigation_prompt = convert_walking_response_to_ros_prompt(walking_response)
        except ValueError as exc:
            ros_navigation_error = str(exc)

    print("=" * 60)
    print("输入坐标(原始):")
    print(f"  raw_input={args.coord}")
    print(f"  raw_latitude={raw_lat}")
    print(f"  raw_longitude={raw_lon}")
    print(f"  format={args.format}")
    print()
    print("输入坐标(解析后 WGS84 十进制度数):")
    print(f"  latitude={input_lat:.8f}")
    print(f"  longitude={input_lon:.8f}")
    print(f"  lat_format={lat_format_used}")
    print(f"  lon_format={lon_format_used}")
    print(f"  transform_enabled={transform_enabled}")
    if transform_enabled:
        print(f"  transform_api=amap_coordinate_convert")
        print(f"  coordsys={args.coordsys}")
        print()
        print("查询坐标(GCJ-02/火星系):")
    else:
        print()
        print("查询坐标(未转换，直接使用解析后坐标):")
    print(f"  latitude={query_lat:.8f}")
    print(f"  longitude={query_lon:.8f}")
    print()
    print("目标地点(高德搜索):")
    print(f"  search_mode={args.search_mode}")
    print(f"  name={poi.get('name', '')}")
    print(f"  address={poi.get('address', '')}")
    print(f"  cityname={poi.get('cityname', '')}")
    print(f"  adname={poi.get('adname', '')}")
    print(f"  latitude={target_lat:.8f}")
    print(f"  longitude={target_lon:.8f}")
    if args.search_mode == "around":
        print(f"  radius_m={args.radius}")
        print(f"  amap_distance_m={amap_distance}")
    print()
    print("误差:")
    print(f"  distance_m={error_m:.3f}")
    print("=" * 60)

    print()
    print("步行导航(高德):")
    if walking_summary is not None:
        walking_distance = str(walking_summary.get("distance", ""))
        walking_duration = str(walking_summary.get("duration", ""))
        try:
            walking_duration_text = format_duration_text(int(float(walking_duration)))
        except (TypeError, ValueError):
            walking_duration_text = "N/A"

        print(f"  origin={walking_summary.get('origin', '')}")
        print(f"  destination={walking_summary.get('destination', '')}")
        print(f"  distance_m={walking_distance}")
        print(f"  duration_s={walking_duration}")
        print(f"  duration_text={walking_duration_text}")

        steps = walking_summary.get("steps", [])
        if isinstance(steps, list) and steps:
            total_steps = len(steps)
            display_steps = steps[: max(args.walking_steps_limit, 0)]
            print(f"  steps_total={total_steps}")
            print()
            print("步行步骤:")
            for index, step in enumerate(display_steps, start=1):
                if not isinstance(step, dict):
                    continue
                instruction = str(step.get("instruction", ""))
                step_distance = str(step.get("distance", ""))
                step_duration = str(step.get("duration", ""))
                print(
                    f"  {index}. {instruction} | distance={step_distance}m | duration={step_duration}s"
                )
            if len(display_steps) < total_steps:
                print(f"  ... 其余 {total_steps - len(display_steps)} 步未显示")
        else:
            print("  steps_total=0")
    else:
        print(f"  获取失败: {walking_error}")

    print()
    print("步行步骤对齐途径点(对照视图):")
    if step_aligned_payload is not None:
        print(f"  total_waypoints={step_aligned_payload.get('total_waypoints', 0)}")
        print(f"  total_distance_m={step_aligned_payload.get('total_distance', 0)}")
        aligned_waypoints = step_aligned_payload.get("waypoints", [])
        if isinstance(aligned_waypoints, list) and aligned_waypoints:
            for index, waypoint in enumerate(aligned_waypoints, start=1):
                if not isinstance(waypoint, dict):
                    continue
                print(
                    f"  {index}. instruction={waypoint.get('instruction', '')} | "
                    f"position={waypoint.get('position', [])} | "
                    f"bearing={waypoint.get('bearing', 0)} | "
                    f"distance={waypoint.get('distance', 0)}"
                )
        else:
            print("  total_waypoints=0")
    else:
        print(f"  获取失败: {step_aligned_error or walking_error or '未知错误'}")

    print()
    print("ROS Navigation Payload(task_id=3):")
    if ros_navigation_payload is not None and ros_navigation_prompt is not None:
        print(f"  total_waypoints={ros_navigation_payload.get('total_waypoints', 0)}")
        print(f"  total_distance_m={ros_navigation_payload.get('total_distance', 0)}")
        print(f"  origin={ros_navigation_payload.get('origin', '')}")
        print(f"  destination={ros_navigation_payload.get('destination', '')}")
        print("  rostopic_prompt_json=")
        print(f"  {ros_navigation_prompt}")

        ros_waypoints = ros_navigation_payload.get("waypoints", [])
        if isinstance(ros_waypoints, list) and ros_waypoints:
            print()
            print("途径点详情:")
            for index, waypoint in enumerate(ros_waypoints, start=1):
                if not isinstance(waypoint, dict):
                    continue
                print(
                    f"  {index}. position={waypoint.get('position', [])} | "
                    f"bearing={waypoint.get('bearing', 0)} | "
                    f"distance={waypoint.get('distance', 0)}"
                )
    else:
        print(f"  获取失败: {ros_navigation_error or walking_error or '未知错误'}")

    if len(pois) > 1:
        print()
        print("候选结果概览:")
        for index, item in enumerate(pois):
            item_distance = format_poi_distance(item.get("distance", ""), args.search_mode)
            item_location = str(item.get("location", ""))
            print(
                f"  [{index}] {item.get('name', '')} | "
                f"distance={item_distance} | "
                f"location={item_location} | "
                f"{item.get('cityname', '')}{item.get('adname', '')} | "
                f"{item.get('address', '')}"
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
