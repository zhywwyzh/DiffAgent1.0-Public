
# -*- coding: utf-8 -*-
"""Semantic layer for the refactored vision subsystem."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import requests

from .media import to_data_url
from .models import MediaAsset, VisionAnalysis, VisionRequest, VisionState
from .settings import ResolvedVisionSettings

logger = logging.getLogger(__name__)


def default_instruction(
    request: VisionRequest,
    settings: ResolvedVisionSettings,
) -> str:
    if request.capability == "photo":
        return settings.prompt.photo_instruction
    if request.capability == "observation":
        return settings.prompt.observation_instruction
    return settings.prompt.video_instruction


def compose_instruction(
    request: VisionRequest,
    settings: ResolvedVisionSettings,
) -> str:
    user_instruction = request.summary_instruction.strip()
    base = user_instruction or default_instruction(request, settings)
    formatter = settings.prompt.response_format_instruction.strip()
    if formatter:
        return f"{base}\n\n{formatter}"
    return base


def build_user_content(
    *,
    asset: MediaAsset,
    asset_url: str,
    instruction: str,
) -> list[dict[str, Any]]:
    if asset.kind == "image":
        return [
            {"type": "text", "text": instruction},
            {"type": "image_url", "image_url": {"url": asset_url}},
        ]
    return [
        {"type": "text", "text": instruction},
        {"type": "video_url", "video_url": {"url": asset_url}},
    ]


def extract_completion_text(data: dict[str, Any]) -> str:
    content = data["choices"][0]["message"]["content"]
    if isinstance(content, str):
        return content.strip()

    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if (
                isinstance(block, dict)
                and block.get("type") == "text"
                and block.get("text")
            ):
                parts.append(str(block["text"]))
        return "\n".join(parts).strip()

    return str(content).strip()


def _call_vl_model_blocking(
    *,
    settings: ResolvedVisionSettings,
    asset: MediaAsset,
    instruction: str,
) -> str:
    if not settings.llm.model or not settings.llm.base_url:
        raise RuntimeError("未配置视觉模型(model/base_url)")

    default_mime = "image/png" if asset.kind == "image" else "video/mp4"
    asset_url = to_data_url(
        asset.uri,
        settings.llm.max_file_size_mb,
        default_mime,
    )

    payload = {
        "model": settings.llm.model,
        "messages": [
            {
                "role": "user",
                "content": build_user_content(
                    asset=asset,
                    asset_url=asset_url,
                    instruction=instruction,
                ),
            }
        ],
        "temperature": settings.llm.temperature,
    }

    headers = {"Content-Type": "application/json"}
    if settings.llm.api_key:
        headers["Authorization"] = f"Bearer {settings.llm.api_key}"

    url = settings.llm.base_url.rstrip("/") + "/chat/completions"
    resp = requests.post(
        url,
        headers=headers,
        json=payload,
        timeout=settings.llm.timeout_sec,
    )
    resp.raise_for_status()
    return extract_completion_text(resp.json())


def _coerce_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        cleaned = value.strip()
        return [cleaned] if cleaned else []
    if isinstance(value, list):
        result: list[str] = []
        for item in value:
            cleaned = str(item).strip()
            if cleaned:
                result.append(cleaned)
        return result
    cleaned = str(value).strip()
    return [cleaned] if cleaned else []


def _extract_json_payload(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    if not text:
        return {}

    try:
        payload = json.loads(text)
        return payload if isinstance(payload, dict) else {}
    except Exception:  # pylint: disable=broad-except
        pass

    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            payload = json.loads(text[start : end + 1])
            return payload if isinstance(payload, dict) else {}
        except Exception:  # pylint: disable=broad-except
            return {}
    return {}


def _payload_to_state(payload: dict[str, Any], raw_text: str) -> VisionState:
    if not payload:
        cleaned = raw_text.strip()
        return VisionState(
            conclusion=cleaned,
            uncertainty="模型输出未成功解析为结构化 JSON。",
        )

    return VisionState(
        scene=str(
            payload.get("scene")
            or payload.get("environment")
            or payload.get("summary")
            or ""
        ).strip(),
        objects=_coerce_str_list(payload.get("objects")),
        risks=_coerce_str_list(payload.get("risks")),
        temporal_events=_coerce_str_list(
            payload.get("temporal_events") or payload.get("time_sequence")
        ),
        conclusion=str(
            payload.get("conclusion") or payload.get("summary") or ""
        ).strip(),
        uncertainty=str(payload.get("uncertainty") or "").strip(),
    )


async def analyze_media(
    asset: MediaAsset,
    request: VisionRequest,
    settings: ResolvedVisionSettings,
    run_dir: Path,
) -> tuple[VisionAnalysis, dict[str, str]]:
    """Analyze normalized media and persist semantic artifacts."""
    instruction = compose_instruction(request, settings)
    raw_text = await asyncio.to_thread(
        _call_vl_model_blocking,
        settings=settings,
        asset=asset,
        instruction=instruction,
    )
    structured_payload = _extract_json_payload(raw_text)
    state = _payload_to_state(structured_payload, raw_text)
    analysis = VisionAnalysis(
        state=state,
        raw_text=raw_text,
        structured_payload=structured_payload,
        model=settings.llm.model,
        instruction=instruction,
    )

    raw_text_path = run_dir / "analysis.txt"
    raw_text_path.write_text(raw_text, encoding="utf-8")
    structured_path = run_dir / "analysis.json"
    structured_path.write_text(
        json.dumps(
            {
                "state": analysis.state.model_dump(mode="json"),
                "raw_text": analysis.raw_text,
                "structured_payload": analysis.structured_payload,
                "model": analysis.model,
                "instruction": analysis.instruction,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return analysis, {
        "analysis_text_path": str(raw_text_path),
        "analysis_json_path": str(structured_path),
    }
