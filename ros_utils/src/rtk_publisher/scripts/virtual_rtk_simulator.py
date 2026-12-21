#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""虚拟 RTK 模拟器。

默认以 ROS topic 方式发布 RTK 模拟数据，供 CoPaw 直接订阅。
如需兼容旧的 stdout/管道模式，可使用 `--output-mode stdout`。
"""
from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path
from typing import Iterator
import logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)

QUALITY_DESCRIPTION = {
    0: "无效",
    1: "GPS单点定位",
    2: "DGPS差分定位",
    4: "RTK固定解",
    5: "RTK浮点解",
    6: "惯性导航",
}


def _add_python_path(path: Path) -> bool:
    if not path.exists():
        return False
    path_str = str(path)
    if path_str not in sys.path:
        sys.path.insert(0, path_str)
    return True


def bootstrap_ros_python() -> list[str]:
    """补齐常见 ROS Python 路径，兼容未显式 source 的场景。"""
    current_dir = Path(__file__).resolve().parent
    ros_utils_root = current_dir.parent / "ros_ws" / "ros_utils"
    candidates = [
        Path("/opt/ros/noetic/lib/python3/dist-packages"),
        ros_utils_root / "devel" / "lib" / "python3" / "dist-packages",
    ]
    added: list[str] = []
    for candidate in candidates:
        if _add_python_path(candidate):
            added.append(str(candidate))
    return added


def calculate_checksum(sentence: str) -> str:
    """计算 NMEA 校验和。"""
    checksum = 0
    for char in sentence:
        checksum ^= ord(char)
    return f"{checksum:02X}"


def simulate_fix(
    base_lat: float,
    base_lon: float,
    quality: int,
    satellites: int,
    hdop: float,
    altitude: float,
    heading: float,
    add_noise: bool,
) -> dict[str, float | int | str]:
    """生成一帧模拟 RTK fix。"""
    if add_noise:
        latitude = base_lat + random.uniform(-0.00001, 0.00001)
        longitude = base_lon + random.uniform(-0.00001, 0.00001)
        altitude_value = altitude + random.uniform(-0.5, 0.5)
    else:
        latitude = base_lat
        longitude = base_lon
        altitude_value = altitude

    return {
        "latitude": latitude,
        "longitude": longitude,
        "altitude": altitude_value,
        "quality": quality,
        "satellites": satellites,
        "hdop": hdop,
        "heading": heading % 360.0,
        "quality_desc": QUALITY_DESCRIPTION.get(quality, f"未知({quality})"),
    }


def generate_gpgga_from_fix(fix: dict[str, float | int | str]) -> str:
    """把模拟 fix 转成 GPGGA 语句。"""
    latitude = float(fix["latitude"])
    longitude = float(fix["longitude"])
    altitude = float(fix["altitude"])
    quality = int(fix["quality"])
    satellites = int(fix["satellites"])
    hdop = float(fix["hdop"])

    lat_deg = int(abs(latitude))
    lat_min = (abs(latitude) - lat_deg) * 60.0
    lat_nmea = f"{lat_deg:02d}{lat_min:09.6f}"
    lat_dir = "N" if latitude >= 0 else "S"

    lon_deg = int(abs(longitude))
    lon_min = (abs(longitude) - lon_deg) * 60.0
    lon_nmea = f"{lon_deg:03d}{lon_min:09.6f}"
    lon_dir = "E" if longitude >= 0 else "W"

    utc_time = time.strftime("%H%M%S.00", time.gmtime())
    sentence = (
        f"GPGGA,{utc_time},{lat_nmea},{lat_dir},{lon_nmea},{lon_dir},"
        f"{quality},{satellites:02d},{hdop:.1f},{altitude:.4f},M,7.6064,M,,"
    )
    checksum = calculate_checksum(sentence)
    return f"${sentence}*{checksum}"


def generate_gpgga(
    base_lat: float = 33.274,
    base_lon: float = 109.960,
    quality: int = 4,
    satellites: int = 15,
    hdop: float = 1.0,
    altitude: float = 50.0,
    add_noise: bool = True,
) -> str:
    """兼容旧接口，仅返回 NMEA 语句。"""
    fix = simulate_fix(
        base_lat=base_lat,
        base_lon=base_lon,
        quality=quality,
        satellites=satellites,
        hdop=hdop,
        altitude=altitude,
        heading=0.0,
        add_noise=add_noise,
    )
    return generate_gpgga_from_fix(fix)


def simulate_rtk_movement(
    start_lat: float,
    start_lon: float,
    speed_m_per_s: float = 1.0,
    direction_deg: float = 45.0,
) -> Iterator[tuple[float, float]]:
    """模拟 RTK 移动轨迹。"""
    import math

    latitude = start_lat
    longitude = start_lon
    lat_per_meter = 1.0 / 111000.0
    lon_per_meter = 1.0 / (111000.0 * math.cos(math.radians(latitude)))

    while True:
        yield latitude, longitude
        direction_rad = math.radians(direction_deg)
        delta_lat = speed_m_per_s * math.cos(direction_rad) * lat_per_meter
        delta_lon = speed_m_per_s * math.sin(direction_rad) * lon_per_meter
        latitude += delta_lat
        longitude += delta_lon


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="虚拟 RTK 模拟器 - 默认直接发布 ROS topic",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使用方法:
  # 默认直接发布到 ROS topic，CoPaw 可直接订阅
  python3 virtual_rtk_simulator.py

  # 指定 topic
  python3 virtual_rtk_simulator.py --gps-topic /rtk/gps_position --publish-raw-nmea

  # 兼容旧的 stdout/管道模式
  python3 virtual_rtk_simulator.py --output-mode stdout > /tmp/virtual_rtk

  # 模拟移动
  python3 virtual_rtk_simulator.py --move --speed 1.0 --direction 45.0
        """,
    )
    parser.add_argument("--lat", type=float, default=33.274, help="基准纬度")
    parser.add_argument("--lon", type=float, default=109.960, help="基准经度")
    parser.add_argument("--quality", type=int, default=4, choices=[0, 1, 2, 4, 5, 6], help="定位质量")
    parser.add_argument("--satellites", type=int, default=15, help="卫星数量")
    parser.add_argument("--hdop", type=float, default=1.0, help="水平精度因子")
    parser.add_argument("--altitude", type=float, default=50.0, help="海拔高度")
    parser.add_argument("--interval", type=float, default=1.0, help="发送间隔秒数")
    parser.add_argument("--no-noise", action="store_true", help="禁用随机噪声")
    parser.add_argument("--move", action="store_true", help="启用移动模式")
    parser.add_argument("--speed", type=float, default=1.0, help="移动速度 m/s")
    parser.add_argument("--direction", type=float, default=45.0, help="移动方向，0=北，90=东")
    parser.add_argument("--heading", type=float, default=0.0, help="静态模式下的航向角，单位度")
    parser.add_argument("--output-mode", choices=["ros", "stdout"], default="ros", help="输出模式")
    parser.add_argument("--gps-topic", default="/rtk/gps_position", help="GPSPosition topic")
    parser.add_argument("--raw-nmea-topic", default="/rtk/raw_nmea", help="原始 NMEA topic")
    parser.add_argument("--publish-raw-nmea", action="store_true", help="是否同步发布原始 NMEA")
    parser.add_argument("--frame-id", default="gps", help="ROS header.frame_id")
    parser.add_argument("--node-name", default="virtual_rtk_simulator", help="ROS 节点名")
    parser.add_argument("--message-package", default="rtk_publisher", help="GPSPosition 消息包名")
    return parser


def _fix_stream(args) -> Iterator[tuple[dict[str, float | int | str], str]]:
    if args.move:
        movement = simulate_rtk_movement(args.lat, args.lon, args.speed, args.direction)
        for latitude, longitude in movement:
            fix = simulate_fix(
                base_lat=latitude,
                base_lon=longitude,
                quality=args.quality,
                satellites=args.satellites,
                hdop=args.hdop,
                altitude=args.altitude,
                heading=args.direction,
                add_noise=not args.no_noise,
            )
            yield fix, generate_gpgga_from_fix(fix)
    else:
        while True:
            fix = simulate_fix(
                base_lat=args.lat,
                base_lon=args.lon,
                quality=args.quality,
                satellites=args.satellites,
                hdop=args.hdop,
                altitude=args.altitude,
                heading=args.heading,
                add_noise=not args.no_noise,
            )
            yield fix, generate_gpgga_from_fix(fix)


def _run_stdout_mode(args) -> int:
    print("# 虚拟RTK模拟器启动(stdout模式)", file=sys.stderr)
    print(f"# 输出间隔: {args.interval} 秒", file=sys.stderr)
    for _fix, sentence in _fix_stream(args):
        print(sentence, flush=True)
        time.sleep(args.interval)
    return 0


def _run_ros_mode(args) -> int:
    import importlib

    bootstrap_ros_python()
    try:
        import rospy
        from std_msgs.msg import String
    except ModuleNotFoundError as exc:
        message = """无法导入 ROS Python 依赖。
已尝试自动补齐以下常见路径：
  - /opt/ros/noetic/lib/python3/dist-packages
  - /home/hj/hj/VLA_Diff/ros_ws/ros_utils/devel/lib/python3/dist-packages
请确认已经安装 ROS Noetic，并优先执行：
  source /opt/ros/noetic/setup.bash
  source /home/hj/hj/VLA_Diff/ros_ws/ros_utils/devel/setup.bash
如果你正在 venv 中运行，也可以直接继续用当前 python3，本脚本会自动补 sys.path。
原始错误: {exc}""".format(exc=exc)
        raise RuntimeError(message) from exc

    message_module = importlib.import_module(f"{args.message_package}.msg")
    gps_message_cls = getattr(message_module, "GPSPosition")

    rospy.init_node(args.node_name, anonymous=True)
    gps_publisher = rospy.Publisher(args.gps_topic, gps_message_cls, queue_size=10)
    raw_publisher = None
    if args.publish_raw_nmea:
        raw_publisher = rospy.Publisher(args.raw_nmea_topic, String, queue_size=50)

    rospy.loginfo("虚拟 RTK 模拟器启动(ROS 模式)")
    rospy.loginfo("  gps_topic=%s", args.gps_topic)
    rospy.loginfo("  publish_raw_nmea=%s", args.publish_raw_nmea)
    if args.publish_raw_nmea:
        rospy.loginfo("  raw_nmea_topic=%s", args.raw_nmea_topic)

    for fix, sentence in _fix_stream(args):
        if rospy.is_shutdown():
            break

        msg = gps_message_cls()
        msg.header.stamp = rospy.Time.now()
        msg.header.frame_id = args.frame_id
        msg.latitude = float(fix["latitude"])
        msg.longitude = float(fix["longitude"])
        msg.altitude = float(fix["altitude"])
        msg.quality = int(fix["quality"])
        msg.satellites = int(fix["satellites"])
        msg.hdop = float(fix["hdop"])
        msg.heading = float(fix["heading"])
        msg.quality_desc = str(fix["quality_desc"])
        gps_publisher.publish(msg)

        if raw_publisher is not None:
            raw_publisher.publish(String(data=sentence))

        rospy.loginfo(
            "已发布 RTK 模拟消息: lat=%.8f lon=%.8f quality=%s topic=%s",
            msg.latitude,
            msg.longitude,
            msg.quality_desc,
            args.gps_topic,
        )
        time.sleep(args.interval)

    return 0


def main() -> int:
    args = _build_parser().parse_args()
    try:
        if args.output_mode == "stdout":
            return _run_stdout_mode(args)
        return _run_ros_mode(args)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
