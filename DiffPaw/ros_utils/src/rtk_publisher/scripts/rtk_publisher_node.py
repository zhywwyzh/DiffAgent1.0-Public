#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RTK Publisher Node - 无人机端 RTK 串口读取与 ROS topic 广播入口。"""

from __future__ import annotations

import os
import sys
import threading
import time
from datetime import datetime
from typing import Optional

import rospy
import serial
import serial.tools.list_ports
from std_msgs.msg import Header, String

# 添加 src 目录到路径
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from nmea_parser import GNGGAData, HPRData, NMEAParser
from quadrotor_msgs.msg import GPSPosition


_DEFAULT_GPS_TOPIC = "/rtk/gps_position"
_DEFAULT_RAW_NMEA_TOPIC = "/rtk/raw_nmea"


class RTKPublisherNode:
    """RTK 发布节点。"""

    def __init__(self):
        rospy.init_node("rtk_publisher", anonymous=False)

        self.device = rospy.get_param("~device", "auto")
        self.location_filter = rospy.get_param("~location_filter", "") or None
        self.baudrate = int(rospy.get_param("~baudrate", 115200))
        self.quality_threshold = int(rospy.get_param("~quality_threshold", 1))
        self.save_to_file = bool(rospy.get_param("~save_to_file", True))
        self.save_path = rospy.get_param(
            "~save_path",
            "/home/hj/hj/DiffExec/data/rtk/navigate.txt",
        )
        self.publish_rate = float(rospy.get_param("~publish_rate", 1.0))
        self.gps_topic = rospy.get_param("~gps_topic", _DEFAULT_GPS_TOPIC)
        self.raw_nmea_topic = rospy.get_param("~raw_nmea_topic", _DEFAULT_RAW_NMEA_TOPIC)
        self.publish_raw_nmea = bool(rospy.get_param("~publish_raw_nmea", False))
        self.frame_id = rospy.get_param("~frame_id", "gps")
        self.vid = self._parse_int_param("~vid", 0x19D1)
        self.pid = self._parse_int_param("~pid", 0x0001)
        self.heading_max_time_diff = float(rospy.get_param("~heading_max_time_diff", 0.5))
        self.auto_enable_heading_output = bool(
            rospy.get_param("~auto_enable_heading_output", True)
        )
        self.heading_output_command = rospy.get_param(
            "~heading_output_command",
            "GPHPR 1",
        )
        self.startup_command_delay = float(rospy.get_param("~startup_command_delay", 0.0))

        self.pub = rospy.Publisher(self.gps_topic, GPSPosition, queue_size=10)
        self.raw_pub = None
        if self.publish_raw_nmea:
            self.raw_pub = rospy.Publisher(self.raw_nmea_topic, String, queue_size=50)

        self.parser = NMEAParser()
        self._last_publish_monotonic = 0.0
        self._min_publish_interval = 0.0
        self._latest_hpr: Optional[HPRData] = None
        self._pending_gga: Optional[GNGGAData] = None
        self._pending_gga_monotonic: Optional[float] = None
        self._pending_flush_timeout = max(self.heading_max_time_diff, 0.2)

        if self.publish_rate > 0:
            self._min_publish_interval = 1.0 / self.publish_rate

        self.stats = {
            "total": 0,
            "valid": 0,
            "invalid": 0,
            "heading_sentences": 0,
            "heading_updates": 0,
            "published": 0,
            "saved": 0,
            "raw_published": 0,
            "rate_limited": 0,
        }

        if self.save_to_file:
            os.makedirs(os.path.dirname(self.save_path), exist_ok=True)

        rospy.loginfo("RTK Publisher Node initialized")
        rospy.loginfo("  device=%s", self.device)
        rospy.loginfo("  baudrate=%s", self.baudrate)
        rospy.loginfo("  location_filter=%s", self.location_filter or "<none>")
        rospy.loginfo("  quality_threshold=%s", self.quality_threshold)
        rospy.loginfo("  gps_topic=%s", self.gps_topic)
        rospy.loginfo("  publish_raw_nmea=%s", self.publish_raw_nmea)
        if self.publish_raw_nmea:
            rospy.loginfo("  raw_nmea_topic=%s", self.raw_nmea_topic)
        if self.save_to_file:
            rospy.loginfo("  save_path=%s", self.save_path)
        rospy.loginfo("  heading_max_time_diff=%s", self.heading_max_time_diff)
        rospy.loginfo("  auto_enable_heading_output=%s", self.auto_enable_heading_output)
        if self.auto_enable_heading_output:
            rospy.loginfo("  heading_output_command=%s", self.heading_output_command)

    @staticmethod
    def _parse_int_param(param_name, default):
        raw_value = rospy.get_param(param_name, default)
        if isinstance(raw_value, str):
            return int(raw_value, 0)
        return int(raw_value)

    def find_device(self):
        """按 VID/PID 和可选 location_filter 自动查找 RTK 串口。"""
        for port in serial.tools.list_ports.comports():
            if port.vid != self.vid or port.pid != self.pid:
                continue
            if self.location_filter and self.location_filter not in (port.location or ""):
                continue
            rospy.loginfo("Found RTK device: %s (location=%s)", port.device, port.location)
            return port.device
        return None

    def save_to_file_func(self, data: GNGGAData):
        """保存定位和航向信息到文件"""
        if not self.save_to_file:
            return

        try:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            heading_part = (
                f" | 航向角: {data.heading:.2f}°"
                if data.has_heading
                else " | 航向角: N/A"
            )
            line = (
                f"{timestamp} | "
                f"经度: {data.longitude:.8f} | "
                f"纬度: {data.latitude:.8f} | "
                f"质量: {data.quality_description} | "
                f"卫星: {data.satellites} | "
                f"HDOP: {data.hdop} | "
                f"海拔: {data.altitude:.2f}m"
                f"{heading_part}\n"
            )
            with open(self.save_path, "a", encoding="utf-8") as file_obj:
                file_obj.write(line)
            self.stats["saved"] += 1
        except Exception as exc:  # pylint: disable=broad-except
            rospy.logwarn("Failed to save RTK data to file: %s", exc)

    def publish_raw_sentence(self, sentence: str):
        """发布原始NMEA语句"""
        if self.raw_pub is None:
            return
        self.raw_pub.publish(String(data=sentence))
        self.stats["raw_published"] += 1

    def publish_gps_position(self, data: GNGGAData):
        """发布统一的GPSPosition消息"""
        now = time.monotonic()
        if (
            self._min_publish_interval > 0
            and (now - self._last_publish_monotonic) < self._min_publish_interval
        ):
            self.stats["rate_limited"] += 1
            return

        msg = GPSPosition()
        msg.header = Header()
        msg.header.stamp = rospy.Time.now()
        msg.header.frame_id = self.frame_id
        msg.latitude = data.latitude
        msg.longitude = data.longitude
        msg.altitude = data.altitude
        msg.quality = data.quality
        msg.satellites = data.satellites
        msg.hdop = data.hdop
        msg.heading = float(data.heading) if data.has_heading else float("nan")
        msg.quality_desc = data.quality_description

        self.pub.publish(msg)
        self._last_publish_monotonic = now
        self.stats["published"] += 1

    def _send_heading_output_command(self, serial_obj: serial.Serial):
        """按需发送GPHPR 1,让模组开始输出HPR语句"""
        if not self.auto_enable_heading_output:
            return

        command = (self.heading_output_command or "").strip()
        if not command:
            rospy.logwarn("auto_enable_heading_output为true,但heading_output_command为空")
            return

        try:
            if self.startup_command_delay > 0:
                time.sleep(self.startup_command_delay)

            payload = f"{command}\r\n".encode("ascii", errors="ignore")
            serial_obj.write(payload)
            serial_obj.flush()
            rospy.loginfo("Sent RTK heading output command: %s", command)
        except Exception as exc:  # pylint: disable=broad-except
            rospy.logwarn("Failed to send heading output command: %s", exc)

    def _clear_pending_gga(self):
        """清除等待配对的GGA"""
        self._pending_gga = None
        self._pending_gga_monotonic = None

    def _flush_pending_gga(self, force: bool = False):
        """在等不到同周期HPR时兜底发布GGA"""
        if self._pending_gga is None:
            return

        if not force and self._pending_gga_monotonic is not None:
            age = time.monotonic() - self._pending_gga_monotonic
            if age < self._pending_flush_timeout:
                return

        pending_gga = self._pending_gga
        self._clear_pending_gga()
        self.process_data(pending_gga)

    def _handle_gga_sentence(self, sentence: str):
        """处理GGA语句"""
        data = self.parser.parse_gngga(sentence)
        if data is None:
            self.stats["invalid"] += 1
            return

        self.stats["valid"] += 1
        if self._pending_gga is not None:
            self._flush_pending_gga(force=True)

        merged = self.parser.merge_gga_with_hpr(
            data,
            self._latest_hpr,
            self.heading_max_time_diff,
        )
        if merged.has_heading:
            self.process_data(merged)
            return

        self._pending_gga = data
        self._pending_gga_monotonic = time.monotonic()

    def _handle_hpr_sentence(self, sentence: str):
        """处理HPR/HPR2语句"""
        data = self.parser.parse_hpr(sentence)
        if data is None:
            self.stats["invalid"] += 1
            return

        self.stats["heading_sentences"] += 1
        self._latest_hpr = data

        if self._pending_gga is None:
            return

        if not self.parser.is_same_utc_time(
            self._pending_gga.utc_time,
            data.utc_time,
            self.heading_max_time_diff,
        ):
            return

        pending_gga = self._pending_gga
        self._clear_pending_gga()
        self.process_data(pending_gga)

    def process_data(self, data: GNGGAData):
        """将一帧RTK数据落地到文件和ROS消息"""
        data = self.parser.merge_gga_with_hpr(data, self._latest_hpr, self.heading_max_time_diff)
        if data.has_heading:
            self.stats["heading_updates"] += 1

        self.save_to_file_func(data)

        if data.quality >= self.quality_threshold:
            self.publish_gps_position(data)
        else:
            rospy.logdebug(
                "Quality too low: %s < %s",
                data.quality,
                self.quality_threshold,
            )

    def read_from_serial(self, device_path):
        """串口读取模式"""
        try:
            with serial.Serial(device_path, self.baudrate, timeout=1) as serial_obj:
                rospy.loginfo("Connected to RTK device: %s", device_path)
                self._send_heading_output_command(serial_obj)
                while not rospy.is_shutdown():
                    if serial_obj.in_waiting:
                        self.process_buffer(serial_obj.read(serial_obj.in_waiting))
                    else:
                        self._flush_pending_gga()
                    time.sleep(0.05)
        except serial.SerialException as exc:
            rospy.logerr("Serial connection failed: %s", exc)
        except Exception as exc:  # pylint: disable=broad-except
            rospy.logerr("Error reading serial RTK data: %s", exc)
        finally:
            self._flush_pending_gga(force=True)

    def read_from_file(self, file_path):
        """文件/管道读取模式"""
        try:
            with open(file_path, "rb") as file_obj:
                rospy.loginfo("Opened RTK data source: %s", file_path)
                buffer = b""
                while not rospy.is_shutdown():
                    chunk = file_obj.read(1024)
                    if chunk:
                        buffer += chunk
                        while b"\n" in buffer:
                            line, buffer = buffer.split(b"\n", 1)
                            if line:
                                self.process_buffer(line + b"\n")
                    else:
                        self._flush_pending_gga()
                        time.sleep(0.1)
        except Exception as exc:  # pylint: disable=broad-except
            rospy.logerr("Error reading file RTK data: %s", exc)
        finally:
            self._flush_pending_gga(force=True)

    def process_buffer(self, buffer: bytes):
        """处理一段串口/文件缓冲区数据"""
        sentences = self.parser.extract_relevant_sentences_from_buffer(buffer)
        for sentence in sentences:
            self.stats["total"] += 1
            self.publish_raw_sentence(sentence)

            if sentence.startswith(("$GNGGA", "$GPGGA")):
                self._handle_gga_sentence(sentence)
            else:
                self._handle_hpr_sentence(sentence)

    def run(self):
        """启动主读取循环"""
        device_path = self.device
        if device_path == "auto":
            device_path = self.find_device()
            if not device_path:
                rospy.logerr(
                    "No RTK device found for VID=%s PID=%s",
                    hex(self.vid),
                    hex(self.pid),
                )
                return

        is_file = os.path.exists(device_path) and not device_path.startswith("/dev/tty")
        if is_file:
            rospy.loginfo("Using file mode: %s", device_path)
            self.read_from_file(device_path)
        else:
            rospy.loginfo("Using serial mode: %s", device_path)
            self.read_from_serial(device_path)

    def print_stats(self):
        """周期性打印统计信息"""
        rospy.loginfo(
            (
                "Stats: total=%s valid_gga=%s invalid=%s heading_sentences=%s "
                "heading_updates=%s published=%s raw_published=%s saved=%s "
                "rate_limited=%s"
            ),
            self.stats["total"],
            self.stats["valid"],
            self.stats["invalid"],
            self.stats["heading_sentences"],
            self.stats["heading_updates"],
            self.stats["published"],
            self.stats["raw_published"],
            self.stats["saved"],
            self.stats["rate_limited"],
        )


def main():
    try:
        node = RTKPublisherNode()

        def stats_timer():
            while not rospy.is_shutdown():
                rospy.sleep(10.0)
                node.print_stats()

        stats_thread = threading.Thread(target=stats_timer, daemon=True)
        stats_thread.start()
        node.run()
    except rospy.ROSInterruptException:
        pass
    except Exception as exc:  # pylint: disable=broad-except
        rospy.logerr("Node failed: %s", exc)


if __name__ == "__main__":
    main()
