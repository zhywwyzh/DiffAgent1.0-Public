#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RTK定位服务
提供实时RTK经纬度更新功能,并在可用时附带航向角信息
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime
from typing import Callable, Optional

import serial
import serial.tools.list_ports

from .nmea_parser import GNGGAData, HPRData, NMEAParser

logger = logging.getLogger(__name__)


class RTKLocationProvider:
    """RTK位置提供者 - 线程安全的位置缓存"""

    def __init__(self):
        self._lock = threading.RLock()
        self._latest_location: Optional[tuple[float, float]] = None  # (经度, 纬度)
        self._latest_data: Optional[GNGGAData] = None
        self._last_update_time: Optional[float] = None
        self._update_count: int = 0

    def update(self, data: GNGGAData) -> None:
        """更新位置信息"""
        with self._lock:
            self._latest_location = (data.longitude, data.latitude)
            self._latest_data = data
            self._last_update_time = time.time()
            self._update_count += 1

    def get_location(self) -> Optional[tuple[float, float]]:
        """获取最新位置"""
        with self._lock:
            return self._latest_location

    def get_latest_data(self) -> Optional[GNGGAData]:
        """获取最新的完整RTK数据"""
        with self._lock:
            return self._latest_data

    def get_age_seconds(self) -> Optional[float]:
        """获取位置数据年龄(秒)"""
        with self._lock:
            if self._last_update_time is None:
                return None
            return time.time() - self._last_update_time

    def is_fresh(self, max_age_seconds: float = 5.0) -> bool:
        """检查位置数据是否新鲜"""
        age = self.get_age_seconds()
        return age is not None and age <= max_age_seconds

    def get_update_count(self) -> int:
        """获取更新次数"""
        with self._lock:
            return self._update_count

    def clear(self) -> None:
        """清除位置数据"""
        with self._lock:
            self._latest_location = None
            self._latest_data = None
            self._last_update_time = None
            self._update_count = 0


class RTKService:
    """RTK定位服务 - 后台线程持续读取RTK数据"""

    def __init__(
        self,
        vid: int = 0x19D1,
        pid: int = 0x0001,
        baudrate: int = 115200,
        location_filter: str = None,
        on_location_update: Optional[Callable[[GNGGAData], None]] = None,
        quality_threshold: int = 1,  # 最低质量要求(1=GPS, 4=RTK固定解)
        save_to_file: bool = True,  # 是否保存到文件
        save_file_path: str = "data/rtk/navigate.txt",  # 保存文件路径
        heading_max_time_diff: float = 0.5,  # GGA/HPR最大允许时间差
        auto_enable_heading_output: bool = True,  # 是否自动发送GPHPR 1
        heading_output_command: str = "GPHPR 1",  # 启动后发送的Heading输出命令
        startup_command_delay: float = 0.0,  # 串口连通后的命令发送延时
    ):
        """
        初始化RTK服务

        Args:
            vid: USB Vendor ID
            pid: USB Product ID
            baudrate: 波特率
            location_filter: USB位置筛选(如".6")
            on_location_update: 位置更新回调函数
            quality_threshold: 最低定位质量要求
            save_to_file: 是否保存经纬度到文件
            save_file_path: 保存文件路径(相对于项目根目录)
            heading_max_time_diff: GGA/HPR按UTC匹配时允许的最大时间差
            auto_enable_heading_output: 是否在连接串口后自动发送航向输出命令
            heading_output_command: 航向输出命令,默认发送GPHPR 1
            startup_command_delay: 串口连接建立后的命令发送延时
        """
        self.vid = vid
        self.pid = pid
        self.baudrate = baudrate
        self.location_filter = location_filter
        self.quality_threshold = quality_threshold
        self.save_to_file = save_to_file
        self.save_file_path = save_file_path
        self.heading_max_time_diff = float(heading_max_time_diff)
        self.auto_enable_heading_output = bool(auto_enable_heading_output)
        self.heading_output_command = heading_output_command
        self.startup_command_delay = float(startup_command_delay)

        self.parser = NMEAParser()
        self.location_provider = RTKLocationProvider()

        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._running = False
        self._on_location_update = on_location_update
        self._latest_hpr: Optional[HPRData] = None
        self._pending_gga: Optional[GNGGAData] = None
        self._pending_gga_monotonic: Optional[float] = None
        self._pending_flush_timeout = max(self.heading_max_time_diff, 0.2)

        self._stats = {
            "total_sentences": 0,
            "valid_sentences": 0,
            "invalid_sentences": 0,
            "heading_sentences": 0,
            "heading_updates": 0,
            "rtk_fixed": 0,
            "rtk_float": 0,
        }

        if self.save_to_file:
            self._ensure_save_directory()

    def _ensure_save_directory(self) -> None:
        """确保保存目录存在"""
        save_dir = os.path.dirname(self.save_file_path)
        if save_dir and not os.path.exists(save_dir):
            try:
                os.makedirs(save_dir, exist_ok=True)
                logger.info("创建RTK数据保存目录: %s", save_dir)
            except Exception as exc:  # pylint: disable=broad-except
                logger.error("创建保存目录失败: %s", exc)

    def _save_location_to_file(self, data: GNGGAData) -> None:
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
            with open(self.save_file_path, "a", encoding="utf-8") as file_obj:
                file_obj.write(line)
        except Exception as exc:  # pylint: disable=broad-except
            logger.error("保存位置到文件失败: %s", exc)

    def _send_heading_output_command(self, serial_obj: serial.Serial) -> None:
        """在串口建立后按需发送HPR输出命令"""
        if not self.auto_enable_heading_output:
            return

        command = (self.heading_output_command or "").strip()
        if not command:
            logger.warning("已启用自动航向输出,但heading_output_command为空")
            return

        try:
            if self.startup_command_delay > 0:
                time.sleep(self.startup_command_delay)

            payload = f"{command}\r\n".encode("ascii", errors="ignore")
            serial_obj.write(payload)
            serial_obj.flush()
            logger.info("已发送RTK航向输出命令: %s", command)
        except Exception as exc:  # pylint: disable=broad-except
            logger.warning("发送RTK航向输出命令失败: %s", exc)

    def _clear_pending_gga(self) -> None:
        """清除等待配对的GGA语句"""
        self._pending_gga = None
        self._pending_gga_monotonic = None

    def _flush_pending_gga(self, force: bool = False) -> None:
        """在HPR缺席时兜底输出等待中的GGA"""
        if self._pending_gga is None:
            return

        if not force and self._pending_gga_monotonic is not None:
            age = time.monotonic() - self._pending_gga_monotonic
            if age < self._pending_flush_timeout:
                return

        pending_gga = self._pending_gga
        self._clear_pending_gga()
        self._commit_gga_data(pending_gga)

    def _commit_gga_data(self, data: GNGGAData) -> None:
        """将一帧GGA数据真正落地到缓存、文件和回调"""
        data = self.parser.merge_gga_with_hpr(data, self._latest_hpr, self.heading_max_time_diff)
        if data.has_heading:
            self._stats["heading_updates"] += 1

        if data.is_rtk_fixed:
            self._stats["rtk_fixed"] += 1
        elif data.is_rtk_float:
            self._stats["rtk_float"] += 1

        self._save_location_to_file(data)

        if data.quality < self.quality_threshold:
            logger.debug(
                "RTK定位质量不足: %s (要求>=%s), 已保存但不更新位置",
                data.quality_description,
                self.quality_threshold,
            )
            return

        self.location_provider.update(data)

        heading_message = f", 航向角={data.heading:.2f}°" if data.has_heading else ", 航向角=N/A"
        logger.debug(
            "RTK位置更新: 经度=%.8f, 纬度=%.8f, 质量=%s, 卫星=%s%s",
            data.longitude,
            data.latitude,
            data.quality_description,
            data.satellites,
            heading_message,
        )

        if self._on_location_update:
            try:
                self._on_location_update(data)
            except Exception as exc:  # pylint: disable=broad-except
                logger.error("位置更新回调函数出错: %s", exc)

    def _handle_gga_sentence(self, sentence: str) -> None:
        """处理一条GGA语句"""
        data = self.parser.parse_gngga(sentence)
        if data is None:
            self._stats["invalid_sentences"] += 1
            return

        self._stats["valid_sentences"] += 1

        if self._pending_gga is not None:
            self._flush_pending_gga(force=True)

        data_with_heading = self.parser.merge_gga_with_hpr(
            data,
            self._latest_hpr,
            self.heading_max_time_diff,
        )
        if data_with_heading.has_heading:
            self._commit_gga_data(data_with_heading)
            return

        self._pending_gga = data
        self._pending_gga_monotonic = time.monotonic()

    def _handle_hpr_sentence(self, sentence: str) -> None:
        """处理一条HPR/HPR2语句"""
        data = self.parser.parse_hpr(sentence)
        if data is None:
            self._stats["invalid_sentences"] += 1
            return

        self._stats["heading_sentences"] += 1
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
        self._commit_gga_data(pending_gga)

    def find_device(self) -> Optional[str]:
        """查找RTK设备"""
        ports = serial.tools.list_ports.comports()
        for port in ports:
            if port.vid != self.vid or port.pid != self.pid:
                continue

            if self.location_filter and (
                not port.location or self.location_filter not in port.location
            ):
                continue

            logger.info(
                "找到RTK设备: %s (VID=%s, PID=%s)",
                port.device,
                hex(port.vid),
                hex(port.pid),
            )
            return port.device

        return None

    def _read_loop(self, device_path: str) -> None:
        """串口读取循环"""
        logger.info("RTK服务启动: %s, 波特率=%s", device_path, self.baudrate)
        is_pipe_or_file = os.path.exists(device_path) and not device_path.startswith("/dev/tty")

        try:
            if is_pipe_or_file:
                logger.info("使用文件模式读取: %s", device_path)
                self._read_from_file(device_path)
            else:
                logger.info("使用串口模式读取: %s", device_path)
                self._read_from_serial(device_path)
        except Exception as exc:  # pylint: disable=broad-except
            logger.error("RTK服务异常: %s", exc)
        finally:
            self._flush_pending_gga(force=True)
            logger.info("RTK服务已停止")
            self._running = False

    def _read_from_serial(self, device_path: str) -> None:
        """从串口读取数据"""
        try:
            with serial.Serial(device_path, self.baudrate, timeout=1) as serial_obj:
                logger.info("成功连接到RTK设备: %s", device_path)
                self._send_heading_output_command(serial_obj)

                while not self._stop_event.is_set():
                    try:
                        if serial_obj.in_waiting:
                            data = serial_obj.read(serial_obj.in_waiting)
                            self._process_buffer(data)
                        else:
                            self._flush_pending_gga()

                        time.sleep(0.05)
                    except Exception as exc:  # pylint: disable=broad-except
                        logger.error("读取RTK数据时出错: %s", exc)
                        time.sleep(1)
        except serial.SerialException as exc:
            logger.error("RTK串口连接失败: %s", exc)

    def _read_from_file(self, file_path: str) -> None:
        """从文件/管道读取数据"""
        try:
            with open(file_path, "rb") as file_obj:
                logger.info("成功打开RTK数据源: %s", file_path)
                buffer = b""
                while not self._stop_event.is_set():
                    try:
                        chunk = file_obj.read(1024)
                        if chunk:
                            buffer += chunk
                            while b"\n" in buffer:
                                line, buffer = buffer.split(b"\n", 1)
                                if line:
                                    self._process_buffer(line + b"\n")
                        else:
                            self._flush_pending_gga()
                            time.sleep(0.1)
                    except Exception as exc:  # pylint: disable=broad-except
                        logger.error("读取RTK数据时出错: %s", exc)
                        time.sleep(1)
        except Exception as exc:  # pylint: disable=broad-except
            logger.error("打开RTK数据源失败: %s", exc)

    def _process_buffer(self, buffer: bytes) -> None:
        """
        处理串口缓冲区数据

        Args:
            buffer: 原始字节数据
        """
        sentences = self.parser.extract_relevant_sentences_from_buffer(buffer)
        for sentence in sentences:
            self._stats["total_sentences"] += 1
            if sentence.startswith(("$GNGGA", "$GPGGA")):
                self._handle_gga_sentence(sentence)
            else:
                self._handle_hpr_sentence(sentence)

    def start(self, device_path: Optional[str] = None) -> bool:
        """启动RTK服务"""
        if self._running:
            logger.warning("RTK服务已在运行")
            return False

        if device_path is None:
            device_path = self.find_device()
            if device_path is None:
                logger.error("未找到RTK设备")
                return False

        self.location_provider.clear()
        self._latest_hpr = None
        self._clear_pending_gga()
        self._stop_event.clear()

        self._thread = threading.Thread(
            target=self._read_loop,
            args=(device_path,),
            daemon=True,
            name="RTKService",
        )
        self._thread.start()
        self._running = True

        logger.info("RTK服务已启动")
        return True

    def stop(self, timeout: float = 5.0) -> None:
        """停止RTK服务"""
        if not self._running:
            return

        logger.info("正在停止RTK服务...")
        self._stop_event.set()

        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)

        self._flush_pending_gga(force=True)
        self._running = False
        logger.info("RTK服务已停止")

    def is_running(self) -> bool:
        """检查服务是否运行中"""
        return self._running

    def get_location(self) -> Optional[tuple[float, float]]:
        """获取最新RTK位置"""
        return self.location_provider.get_location()

    def get_stats(self) -> dict:
        """获取统计信息"""
        stats = self._stats.copy()
        stats["update_count"] = self.location_provider.get_update_count()
        stats["data_age_seconds"] = self.location_provider.get_age_seconds()
        stats["is_fresh"] = self.location_provider.is_fresh()
        return stats

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.stop()


def test_rtk_service():
    """测试RTK服务"""
    import sys

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )

    def on_location_update(data: GNGGAData):
        print(f"\n{'=' * 80}")
        print("RTK位置更新:")
        print(f"  时间: {data.utc_time}")
        print(f"  经度: {data.longitude:.8f}°")
        print(f"  纬度: {data.latitude:.8f}°")
        print(f"  质量: {data.quality_description}")
        print(f"  卫星: {data.satellites}颗")
        print(f"  精度: HDOP={data.hdop}")
        print(f"  海拔: {data.altitude:.2f}m")
        print(f"  航向角: {data.heading:.2f}°" if data.has_heading else "  航向角: N/A")
        print(f"{'=' * 80}")

    service = RTKService(
        vid=0x19D1,
        pid=0x0001,
        baudrate=115200,
        location_filter=".6",
        on_location_update=on_location_update,
        quality_threshold=1,
    )

    if not service.start():
        print("✗ RTK服务启动失败")
        sys.exit(1)

    print("✓ RTK服务已启动,按Ctrl+C退出...")

    try:
        while True:
            time.sleep(5)
            stats = service.get_stats()
            location = service.get_location()

            print("\n统计信息:")
            print(f"  总语句数: {stats['total_sentences']}")
            print(f"  有效GGA语句: {stats['valid_sentences']}")
            print(f"  有效HPR语句: {stats['heading_sentences']}")
            print(f"  生成航向角次数: {stats['heading_updates']}")
            print(f"  RTK固定解: {stats['rtk_fixed']}")
            print(f"  RTK浮点解: {stats['rtk_float']}")
            print(f"  更新次数: {stats['update_count']}")
            print(
                f"  数据年龄: {stats['data_age_seconds']:.1f}秒"
                if stats["data_age_seconds"]
                else "  数据年龄: N/A"
            )
            print(f"  数据新鲜: {'✓' if stats['is_fresh'] else '✗'}")

            latest_data = service.location_provider.get_latest_data()
            if latest_data:
                heading_text = (
                    f", 航向角={latest_data.heading:.2f}°"
                    if latest_data.has_heading
                    else ", 航向角=N/A"
                )
                print(
                    f"  当前位置: 经度={latest_data.longitude:.8f}, "
                    f"纬度={latest_data.latitude:.8f}{heading_text}"
                )
            elif location:
                print(f"  当前位置: 经度={location[0]:.8f}, 纬度={location[1]:.8f}")
            else:
                print("  当前位置: 无")
    except KeyboardInterrupt:
        print("\n\n用户中断")
    finally:
        service.stop()
        print("服务已停止")


if __name__ == "__main__":
    test_rtk_service()
