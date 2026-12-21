#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NMEA 0183协议解析器
专门用于解析RTK模块输出的GGA/HPR语句,提取定位与航向信息
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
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


@dataclass
class HPRData:
    """HPR/HPR2姿态语句解析结果"""

    utc_time: str  # UTC时间 HHMMSS.SS
    heading: float  # 航向角(度)
    pitch: float  # 俯仰角(度)
    roll: float  # 横滚角(度)
    quality: int  # Heading解状态
    satellites: int  # 参与解算卫星数
    age: float  # 差分龄期
    station_id: str  # 基准站ID
    raw_sentence: str  # 原始NMEA语句
    message_type: str = "HPR"  # HPR / HPR2

    @property
    def is_valid(self) -> bool:
        """姿态解是否有效"""
        return self.quality > 0

    @property
    def quality_description(self) -> str:
        """姿态解质量描述"""
        return QUALITY_MAP.get(self.quality, f"未知({self.quality})")


@dataclass
class GNGGAData:
    """GNGGA语句解析结果,可附带同周期HPR姿态信息"""

    utc_time: str  # UTC时间 HHMMSS.SS
    latitude: float  # 纬度(十进制度)
    longitude: float  # 经度(十进制度)
    latitude_raw: str  # 原始纬度 DDMM.MMMMMMMM
    longitude_raw: str  # 原始经度 DDDMM.MMMMMMMM
    lat_direction: str  # N/S
    lon_direction: str  # E/W
    quality: int  # 定位质量 (0=无效, 1=GPS, 2=DGPS, 4=RTK固定解, 5=RTK浮点解)
    satellites: int  # 使用的卫星数量
    hdop: float  # 水平精度因子
    altitude: float  # 海拔高度(米)
    geoid_separation: float  # 大地水准面分离(米)
    raw_sentence: str  # 原始GGA语句
    heading: Optional[float] = None  # 航向角(度)
    pitch: Optional[float] = None  # 俯仰角(度)
    roll: Optional[float] = None  # 横滚角(度)
    heading_quality: Optional[int] = None  # Heading解状态
    heading_satellites: Optional[int] = None  # Heading卫星数
    heading_age: Optional[float] = None  # Heading差分龄期
    heading_station_id: Optional[str] = None  # Heading基准站ID
    heading_raw_sentence: Optional[str] = None  # 原始HPR语句
    heading_message_type: Optional[str] = None  # HPR / HPR2

    @property
    def is_valid(self) -> bool:
        """定位是否有效(质量>0)"""
        return self.quality > 0

    @property
    def is_rtk_fixed(self) -> bool:
        """是否为RTK固定解(最高精度)"""
        return self.quality == 4

    @property
    def is_rtk_float(self) -> bool:
        """是否为RTK浮点解"""
        return self.quality == 5

    @property
    def is_rtk(self) -> bool:
        """是否为RTK解(固定或浮点)"""
        return self.quality in (4, 5)

    @property
    def quality_description(self) -> str:
        """定位质量描述"""
        return QUALITY_MAP.get(self.quality, f"未知({self.quality})")

    @property
    def has_heading(self) -> bool:
        """是否已附带航向角"""
        return self.heading is not None

    @property
    def heading_quality_description(self) -> Optional[str]:
        """航向解质量描述"""
        if self.heading_quality is None:
            return None
        return QUALITY_MAP.get(self.heading_quality, f"未知({self.heading_quality})")


class NMEAParser:
    """NMEA 0183协议解析器"""

    # GNGGA/GPGGA语句正则表达式
    # 支持 $GNGGA 和 $GPGGA 两种格式
    # $GPGGA,092204.999,4250.5589,S,14718.5084,E,1,04,24.4,19.7,M,,,,0000*1F
    # $GNGGA,080702.00,3016.42899618,N,11957.60297739,E,1,15,1.1,50.6683,M,7.6064,M,,*7F
    GNGGA_PATTERN = re.compile(
        r"\$(GN|GP)GGA,"  # 语句标识符(支持GNGGA和GPGGA)
        r"(\d{6}(?:\.\d+)?),"  # UTC时间 hhmmss 或 hhmmss.sss
        r"(\d{4}\.\d+),([NS]),"  # 纬度,方向
        r"(\d{5}\.\d+),([EW]),"  # 经度,方向
        r"(\d+),"  # 定位质量
        r"(\d+),"  # 卫星数量
        r"(\d+\.\d+),"  # HDOP
        r"(-?\d+\.\d+),M,"  # 海拔
        r"(-?\d+\.\d+)?(?:,M)?,"  # 大地水准面分离(可选)
        r"[^*]*"  # 差分数据(可选)
        r"\*([0-9A-F]{2})$"  # 校验和
    )

    # HPR/HPR2语句正则表达式
    # 支持 $GNHPR / $GPHPR / $GNHPR2 / $GPHPR2
    HPR_PATTERN = re.compile(
        r"\$(GN|GP)HPR(2?),"  # 语句标识符(支持HPR/HPR2)
        r"(\d{6}(?:\.\d+)?),"  # UTC时间 hhmmss.ss
        r"(-?\d+(?:\.\d+)?),"  # heading
        r"(-?\d+(?:\.\d+)?),"  # pitch
        r"(-?\d+(?:\.\d+)?),"  # roll
        r"(\d+),"  # QF
        r"(\d+),"  # sat No.
        r"(-?\d+(?:\.\d+)?),"  # age
        r"([^,*]*)"  # stn ID
        r"\*([0-9A-F]{2})$"  # checksum
    )

    RELEVANT_PREFIXES = (
        "$GNGGA",
        "$GPGGA",
        "$GNHPR",
        "$GPHPR",
        "$GNHPR2",
        "$GPHPR2",
    )

    @staticmethod
    def _convert_to_decimal_degrees(raw_value: str, direction: str) -> float:
        """
        将NMEA格式的坐标转换为十进制度

        Args:
            raw_value: NMEA格式坐标 (纬度: DDMM.MMMMMMMM, 经度: DDDMM.MMMMMMMM)
            direction: 方向 (N/S/E/W)

        Returns:
            十进制度数
        """
        if len(raw_value.split(".")[0]) == 4:  # 纬度
            degrees = int(raw_value[:2])
            minutes = float(raw_value[2:])
        else:  # 经度
            degrees = int(raw_value[:3])
            minutes = float(raw_value[3:])

        decimal_degrees = degrees + (minutes / 60.0)
        if direction in ("S", "W"):
            decimal_degrees = -decimal_degrees
        return decimal_degrees

    @staticmethod
    def _calculate_checksum(sentence: str) -> str:
        """
        计算NMEA语句的校验和

        Args:
            sentence: NMEA语句(不含$和*校验和)

        Returns:
            两位十六进制校验和
        """
        checksum = 0
        for char in sentence:
            checksum ^= ord(char)
        return f"{checksum:02X}"

    @staticmethod
    def _verify_checksum(sentence: str) -> bool:
        """
        验证NMEA语句校验和

        Args:
            sentence: 完整NMEA语句

        Returns:
            校验和是否正确
        """
        if "*" not in sentence:
            return False

        data, checksum = sentence.rsplit("*", 1)
        if data.startswith("$"):
            data = data[1:]

        calculated = NMEAParser._calculate_checksum(data)
        return calculated.upper() == checksum.upper()

    @staticmethod
    def utc_to_seconds(utc_time: str) -> Optional[float]:
        """将NMEA UTC时间转为当天秒数"""
        try:
            hours = int(utc_time[0:2])
            minutes = int(utc_time[2:4])
            seconds = float(utc_time[4:])
        except (IndexError, ValueError):
            return None
        return hours * 3600.0 + minutes * 60.0 + seconds

    @classmethod
    def is_same_utc_time(
        cls,
        utc_time_a: str,
        utc_time_b: str,
        max_delta_seconds: float = 0.5,
    ) -> bool:
        """判断两个NMEA UTC时间是否属于同一输出周期"""
        seconds_a = cls.utc_to_seconds(utc_time_a)
        seconds_b = cls.utc_to_seconds(utc_time_b)
        if seconds_a is None or seconds_b is None:
            return False

        delta = abs(seconds_a - seconds_b)
        delta = min(delta, 86400.0 - delta)
        return delta <= max_delta_seconds

    @classmethod
    def parse_gngga(cls, sentence: str) -> Optional[GNGGAData]:
        """
        解析GNGGA/GPGGA语句

        Args:
            sentence: NMEA GNGGA或GPGGA语句

        Returns:
            解析结果,如果解析失败返回None
        """
        sentence = sentence.strip()
        if not cls._verify_checksum(sentence):
            return None

        match = cls.GNGGA_PATTERN.match(sentence)
        if not match:
            return None

        try:
            groups = match.groups()
            utc_time = groups[1]
            lat_raw = groups[2]
            lat_dir = groups[3]
            lon_raw = groups[4]
            lon_dir = groups[5]
            quality = groups[6]
            satellites = groups[7]
            hdop = groups[8]
            altitude = groups[9]
            geoid_sep = groups[10] if groups[10] else "0.0"

            latitude = cls._convert_to_decimal_degrees(lat_raw, lat_dir)
            longitude = cls._convert_to_decimal_degrees(lon_raw, lon_dir)

            return GNGGAData(
                utc_time=utc_time,
                latitude=latitude,
                longitude=longitude,
                latitude_raw=lat_raw,
                longitude_raw=lon_raw,
                lat_direction=lat_dir,
                lon_direction=lon_dir,
                quality=int(quality),
                satellites=int(satellites),
                hdop=float(hdop),
                altitude=float(altitude),
                geoid_separation=float(geoid_sep),
                raw_sentence=sentence,
            )
        except (ValueError, IndexError):
            return None

    @classmethod
    def parse_hpr(cls, sentence: str) -> Optional[HPRData]:
        """
        解析GNHPR/GPHPR/GNHPR2/GPHPR2语句

        Args:
            sentence: NMEA HPR/HPR2语句

        Returns:
            解析结果,如果解析失败返回None
        """
        sentence = sentence.strip()
        if not cls._verify_checksum(sentence):
            return None

        match = cls.HPR_PATTERN.match(sentence)
        if not match:
            return None

        try:
            groups = match.groups()
            message_suffix = groups[1]
            utc_time = groups[2]
            heading = groups[3]
            pitch = groups[4]
            roll = groups[5]
            quality = groups[6]
            satellites = groups[7]
            age = groups[8]
            station_id = groups[9]

            return HPRData(
                utc_time=utc_time,
                heading=float(heading),
                pitch=float(pitch),
                roll=float(roll),
                quality=int(quality),
                satellites=int(satellites),
                age=float(age),
                station_id=station_id,
                raw_sentence=sentence,
                message_type=f"HPR{message_suffix}" if message_suffix else "HPR",
            )
        except (ValueError, IndexError):
            return None

    @classmethod
    def merge_gga_with_hpr(
        cls,
        gga_data: GNGGAData,
        hpr_data: Optional[HPRData],
        max_delta_seconds: float = 0.5,
    ) -> GNGGAData:
        """
        将GGA定位信息与同周期HPR姿态信息合并

        Args:
            gga_data: 已解析的GGA数据
            hpr_data: 已解析的HPR数据
            max_delta_seconds: 允许的UTC时间差

        Returns:
            带可选航向角的GNGGAData
        """
        if hpr_data is None or not hpr_data.is_valid:
            return gga_data

        if not cls.is_same_utc_time(gga_data.utc_time, hpr_data.utc_time, max_delta_seconds):
            return gga_data

        return replace(
            gga_data,
            heading=hpr_data.heading,
            pitch=hpr_data.pitch,
            roll=hpr_data.roll,
            heading_quality=hpr_data.quality,
            heading_satellites=hpr_data.satellites,
            heading_age=hpr_data.age,
            heading_station_id=hpr_data.station_id,
            heading_raw_sentence=hpr_data.raw_sentence,
            heading_message_type=hpr_data.message_type,
        )

    @classmethod
    def extract_relevant_sentences_from_buffer(cls, buffer: bytes) -> list[str]:
        """
        从串口缓冲区提取所有GGA/HPR相关语句

        Args:
            buffer: 串口接收的原始字节数据

        Returns:
            相关NMEA语句列表
        """
        try:
            text = buffer.decode("utf-8", errors="ignore")
        except UnicodeDecodeError:
            return []

        sentences: list[str] = []
        for line in text.splitlines():
            line = line.strip()
            if not line or "*" not in line:
                continue
            if line.startswith(cls.RELEVANT_PREFIXES):
                sentences.append(line)
        return sentences

    @classmethod
    def extract_gngga_from_buffer(cls, buffer: bytes) -> list[str]:
        """
        从串口缓冲区提取所有GNGGA/GPGGA语句

        Args:
            buffer: 串口接收的原始字节数据

        Returns:
            GNGGA/GPGGA语句列表
        """
        return [
            sentence
            for sentence in cls.extract_relevant_sentences_from_buffer(buffer)
            if sentence.startswith(("$GNGGA", "$GPGGA"))
        ]

    @classmethod
    def extract_hpr_from_buffer(cls, buffer: bytes) -> list[str]:
        """
        从串口缓冲区提取所有GNHPR/GPHPR/GNHPR2/GPHPR2语句

        Args:
            buffer: 串口接收的原始字节数据

        Returns:
            HPR/HPR2语句列表
        """
        return [
            sentence
            for sentence in cls.extract_relevant_sentences_from_buffer(buffer)
            if sentence.startswith(("$GNHPR", "$GPHPR"))
        ]


def test_nmea_parser():
    """测试NMEA解析器"""
    print("=" * 80)
    print("NMEA解析器测试")
    print("=" * 80)

    gga_sentence = "$GNGGA,080702.00,3016.42899618,N,11957.60297739,E,4,15,1.1,50.6683,M,7.6064,M,,*7A"
    hpr_sentence = "$GNHPR,081212.00,341.48,-00.64,000.00,4,46,0.00,0999*4F"
    hpr2_sentence = "$GNHPR2,090415.00,088.36,-00.09,000.00,4,30,0.00,0201*73"

    parser = NMEAParser()

    print("\n测试 GGA 解析")
    print("-" * 80)
    gga_data = parser.parse_gngga(gga_sentence)
    if gga_data:
        print("✓ GGA解析成功")
        print(f"  UTC时间: {gga_data.utc_time}")
        print(f"  纬度: {gga_data.latitude:.8f}° {gga_data.lat_direction}")
        print(f"  经度: {gga_data.longitude:.8f}° {gga_data.lon_direction}")
        print(f"  定位质量: {gga_data.quality_description}")
        print(f"  卫星数量: {gga_data.satellites}")
        print(f"  水平精度: {gga_data.hdop}")
        print(f"  海拔高度: {gga_data.altitude:.4f}m")
    else:
        print("✗ GGA解析失败")

    print("\n测试 HPR 解析")
    print("-" * 80)
    hpr_data = parser.parse_hpr(hpr_sentence)
    if hpr_data:
        print("✓ HPR解析成功")
        print(f"  UTC时间: {hpr_data.utc_time}")
        print(f"  航向角: {hpr_data.heading:.2f}°")
        print(f"  俯仰角: {hpr_data.pitch:.2f}°")
        print(f"  横滚角: {hpr_data.roll:.2f}°")
        print(f"  解状态: {hpr_data.quality_description}")
        print(f"  卫星数量: {hpr_data.satellites}")
    else:
        print("✗ HPR解析失败")

    print("\n测试 HPR2 解析")
    print("-" * 80)
    hpr2_data = parser.parse_hpr(hpr2_sentence)
    if hpr2_data:
        print("✓ HPR2解析成功")
        print(f"  语句类型: {hpr2_data.message_type}")
        print(f"  航向角: {hpr2_data.heading:.2f}°")
    else:
        print("✗ HPR2解析失败")

    print("\n测试 GGA + HPR 合并")
    print("-" * 80)
    aligned_gga = parser.parse_gngga(
        "$GNGGA,081212.00,3016.42899618,N,11957.60297739,E,4,15,1.1,50.6683,M,7.6064,M,,*7F"
    )
    if aligned_gga and hpr_data:
        merged = parser.merge_gga_with_hpr(aligned_gga, hpr_data)
        if merged.has_heading:
            print("✓ 合并成功")
            print(f"  航向角: {merged.heading:.2f}°")
            print(f"  俯仰角: {merged.pitch:.2f}°")
            print(f"  横滚角: {merged.roll:.2f}°")
        else:
            print("✗ 合并失败")

    print("\n测试缓冲区提取")
    print("=" * 80)
    buffer = (
        b"$GNGGA,081212.00,3016.42899618,N,11957.60297739,E,4,15,1.1,50.6683,M,7.6064,M,,*7F\r\n"
        b"$GNHPR,081212.00,341.48,-00.64,000.00,4,46,0.00,0999*4F\r\n"
    )
    sentences = parser.extract_relevant_sentences_from_buffer(buffer)
    print(f"提取到 {len(sentences)} 条相关语句:")
    for sentence in sentences:
        print(f"  {sentence}")


if __name__ == "__main__":
    test_nmea_parser()
