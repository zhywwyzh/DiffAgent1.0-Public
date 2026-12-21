# src/copaw/agents/tools/weather.py
import asyncio
import logging
import os
from typing import Any

import requests
from agentscope.message import TextBlock
from agentscope.tool import ToolResponse

from ...config import load_config

logger = logging.getLogger(__name__)


def _text_response(text: str) -> ToolResponse:
    return ToolResponse(content=[TextBlock(type="text", text=text)])


def _get_amap_key() -> str:
    cfg = load_config()
    key = os.getenv("AMAP_KEY", "")
    if key:
        return key
    tools_cfg = getattr(cfg, "tools", None)
    weather_cfg = getattr(tools_cfg, "weather", None) if tools_cfg else None
    return getattr(weather_cfg, "amap_key", "") or ""


def _get_city_candidates(city_name: str) -> list[dict[str, Any]]:
    key = _get_amap_key()
    if not key:
        raise RuntimeError("未配置 AMAP_KEY")
    url = "https://restapi.amap.com/v3/geocode/geo"
    resp = requests.get(url, params={"key": key, "address": city_name}, timeout=5)
    data = resp.json()
    if data.get("status") != "1" or not data.get("geocodes"):
        raise RuntimeError(f"无法获取城市编码：{city_name}")
    return data["geocodes"]


def _fetch_weather_by_adcode(adcode: str) -> dict[str, Any]:
    key = _get_amap_key()
    if not key:
        raise RuntimeError("未配置 AMAP_KEY")
    url = "https://restapi.amap.com/v3/weather/weatherInfo"
    resp = requests.get(
        url,
        params={"key": key, "city": adcode, "extensions": "base"},
        timeout=5,
    )
    data = resp.json()
    if data.get("status") != "1" or not data.get("lives"):
        raise RuntimeError(f"无法获取天气信息：{adcode}")
    return data["lives"][0]


def _get_weather_impl(location: str) -> str:
    geocodes = _get_city_candidates(location)
    if len(geocodes) == 1:
        lives = _fetch_weather_by_adcode(geocodes[0]["adcode"])
        return (
            f"{location}当前天气：{lives['weather']}，"
            f"温度{lives['temperature']}℃，"
            f"风力{lives['windpower']}，风向{lives['winddirection']}。"
        )

    # 复用你原来的“重名地点”逻辑
    results = []
    for g in geocodes[:5]:
        try:
            lives = _fetch_weather_by_adcode(g["adcode"])
            display_name = g.get("formatted_address") or g.get("name") or location
            results.append(
                f"- {display_name}：{lives['weather']}，"
                f"{lives['temperature']}℃，风力{lives['windpower']}，"
                f"风向{lives['winddirection']}"
            )
        except Exception as exc:
            results.append(f"- {g.get('name', location)}：查询失败（{exc}）")

    return (
        f"检测到“{location}”可能对应多个地点：\n"
        + "\n".join(results)
        + "\n请补充更具体的省/市/区/县。"
    )


async def get_weather(location: str) -> ToolResponse:
    if not location or not location.strip():
        return _text_response("天气查询失败：location 不能为空。")
    try:
        text = await asyncio.to_thread(_get_weather_impl, location.strip())
        return _text_response(text)
    except Exception as exc:
        logger.warning("get_weather failed: %s", exc)
        return _text_response(f"天气查询失败：{exc}")