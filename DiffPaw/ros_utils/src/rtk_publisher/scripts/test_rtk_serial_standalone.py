#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立的RTK串口测试脚本 - 不依赖ROS，直接测试串口解析功能

用法:
    # 使用默认COM8端口
    python3 test_rtk_serial_standalone.py

    # 指定串口设备
    python3 test_rtk_serial_standalone.py --device /dev/ttyUSB0

    # 指定波特率
    python3 test_rtk_serial_standalone.py --device COM8 --baudrate 115200
"""

import argparse
import sys
import time
from pathlib import Path

import serial
import serial.tools.list_ports

# 添加nmea_parser路径
SCRIPT_DIR = Path(__file__).parent
SRC_DIR = SCRIPT_DIR.parent / "src"
sys.path.insert(0, str(SRC_DIR))

from nmea_parser import NMEAParser


class RTKSerialTester:
    """独立的RTK串口测试器"""

    def __init__(
        self,
        device: str = "COM8",
        baudrate: int = 115200,
        vid: int = 0x19D1,
        pid: int = 0x0001,
    ):
        self.device = device
        self.baudrate = baudrate
        self.vid = vid
        self.pid = pid
        self.parser = NMEAParser()

        self.stats = {
            "total": 0,
            "valid_gga": 0,
            "invalid": 0,
            "heading_sentences": 0,
        }

    def find_device(self):
        """自动查找RTK设备"""
        print(f"正在查找RTK设备 (VID={hex(self.vid)}, PID={hex(self.pid)})...")
        for port in serial.tools.list_ports.comports():
            print(f"  发现设备: {port.device} (VID={hex(port.vid or 0)}, PID={hex(port.pid or 0)}, location={port.location})")
            if port.vid == self.vid and port.pid == self.pid:
                print(f"✓ 找到RTK设备: {port.device}")
                return port.device
        return None

    def process_buffer(self, buffer: bytes):
        """
        处理串口数据 - 使用与rtk_service.py相同的逻辑

        使用NMEAParser.extract_relevant_sentences_from_buffer()方法
        这与rtk_service.py中的_process_buffer()保持一致
        """
        sentences = self.parser.extract_relevant_sentences_from_buffer(buffer)

        for sentence in sentences:
            self.stats["total"] += 1

            # 打印原始NMEA语句
            print(f"\n[原始] {sentence}")

            if sentence.startswith(("$GNGGA", "$GPGGA")):
                # 解析GGA语句
                data = self.parser.parse_gngga(sentence)
                if data:
                    self.stats["valid_gga"] += 1
                    print(f"[GGA解析成功]")
                    print(f"  经度: {data.longitude:.8f}")
                    print(f"  纬度: {data.latitude:.8f}")
                    print(f"  海拔: {data.altitude:.2f}m")
                    print(f"  质量: {data.quality} ({data.quality_description})")
                    print(f"  卫星数: {data.satellites}")
                    print(f"  HDOP: {data.hdop}")
                    print(f"  UTC时间: {data.utc_time}")
                else:
                    self.stats["invalid"] += 1
                    print(f"[GGA解析失败]")

            elif sentence.startswith(("$GPHPR", "$GNHPR", "$GPHPR2", "$GNHPR2")):
                # 解析HPR语句
                data = self.parser.parse_hpr(sentence)
                if data:
                    self.stats["heading_sentences"] += 1
                    print(f"[HPR解析成功]")
                    print(f"  航向角: {data.heading:.2f}°")
                    print(f"  俯仰角: {data.pitch:.2f}°")
                    print(f"  UTC时间: {data.utc_time}")
                else:
                    self.stats["invalid"] += 1
                    print(f"[HPR解析失败]")

    def run(self):
        """运行串口测试"""
        device_path = self.device

        if device_path == "auto":
            device_path = self.find_device()
            if not device_path:
                print(f"✗ 未找到RTK设备 (VID={hex(self.vid)}, PID={hex(self.pid)})")
                print("\n可用的串口设备:")
                for port in serial.tools.list_ports.comports():
                    print(f"  {port.device}: {port.description}")
                return False

        print(f"\n正在连接到: {device_path} (波特率: {self.baudrate})")
        print("=" * 80)

        try:
            with serial.Serial(device_path, self.baudrate, timeout=1) as ser:
                print(f"✓ 已连接到RTK设备")

                # 发送开启HPR输出指令
                cmd_hpr = b"GPHPR 1\r\n"
                ser.write(cmd_hpr)
                print(f"✓ 已发送指令: {cmd_hpr.decode('ascii').strip()}")

                print(f"按 Ctrl+C 停止测试\n")

                start_time = time.time()
                last_stats_time = start_time

                while True:
                    if ser.in_waiting:
                        buffer = ser.read(ser.in_waiting)
                        self.process_buffer(buffer)
                    else:
                        time.sleep(0.05)

                    # 每10秒打印一次统计
                    now = time.time()
                    if now - last_stats_time >= 10:
                        elapsed = now - start_time
                        print("\n" + "=" * 80)
                        print(f"[统计] 运行时间: {elapsed:.1f}秒")
                        print(f"  总语句数: {self.stats['total']}")
                        print(f"  有效GGA: {self.stats['valid_gga']}")
                        print(f"  航向语句: {self.stats['heading_sentences']}")
                        print(f"  无效语句: {self.stats['invalid']}")
                        print("=" * 80 + "\n")
                        last_stats_time = now

        except serial.SerialException as e:
            print(f"✗ 串口连接失败: {e}")
            return False
        except KeyboardInterrupt:
            print("\n\n用户中断测试")
            return True
        except Exception as e:
            print(f"✗ 错误: {e}")
            return False

        return True


def main():
    parser = argparse.ArgumentParser(
        description="独立的RTK串口测试脚本",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 使用默认COM8端口
  python3 %(prog)s

  # 指定串口设备
  python3 %(prog)s --device /dev/ttyUSB0

  # 自动查找RTK设备
  python3 %(prog)s --device auto
        """
    )

    parser.add_argument(
        "--device",
        default="COM8",
        help="串口设备路径，默认COM8（可设置为auto自动查找）"
    )
    parser.add_argument(
        "--baudrate",
        type=int,
        default=115200,
        help="波特率，默认115200"
    )
    parser.add_argument(
        "--vid",
        type=lambda x: int(x, 0),
        default=0x19D1,
        help="USB VID，默认0x19D1（仅在auto模式下使用）"
    )
    parser.add_argument(
        "--pid",
        type=lambda x: int(x, 0),
        default=0x0001,
        help="USB PID，默认0x0001（仅在auto模式下使用）"
    )

    args = parser.parse_args()

    tester = RTKSerialTester(
        device=args.device,
        baudrate=args.baudrate,
        vid=args.vid,
        pid=args.pid,
    )

    success = tester.run()
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
