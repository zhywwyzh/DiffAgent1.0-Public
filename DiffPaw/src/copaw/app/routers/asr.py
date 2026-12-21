# -*- coding: utf-8 -*-
"""ASR API: speech-to-text service for the frontend."""

from __future__ import annotations

import logging
import os
import base64
import asyncio
import json
from typing import Optional
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile, File, Form, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from starlette.websockets import WebSocketState

from ...config.utils import load_config

router = APIRouter(prefix="/asr", tags=["asr"])
logger = logging.getLogger(__name__)


class AsrTranscriptRequest(BaseModel):
    """ASR transcript request."""

    audio_base64: str
    language: Optional[str] = "zh"
    enable_vad: Optional[bool] = True


class AsrTranscriptResponse(BaseModel):
    """ASR transcript response."""

    transcript: str
    success: bool
    error: Optional[str] = None


def _get_dashscope_api_key() -> str:
    """Get DashScope API key from config or environment."""
    # 首先尝试从环境变量获取
    api_key = os.environ.get("DASHSCOPE_API_KEY", "")
    if api_key:
        return api_key

    # 然后尝试从配置文件获取
    try:
        config = load_config()
        if hasattr(config, "tools") and hasattr(config.tools, "asr"):
            api_key = config.tools.asr.dashscope_api_key
            if api_key:
                return api_key
    except Exception as e:
        logger.warning(f"Failed to get API key from config: {e}")

    return ""


@router.post("/transcript", response_model=AsrTranscriptResponse)
async def transcript_audio(request: AsrTranscriptRequest):
    """Transcribe audio to text using Qwen ASR service.

    Args:
        request: ASR transcript request with base64 encoded audio

    Returns:
        AsrTranscriptResponse with transcript text
    """
    try:
        api_key = _get_dashscope_api_key()
        if not api_key:
            raise HTTPException(
                status_code=500,
                detail="DASHSCOPE_API_KEY not configured. Please set it in environment or config.",
            )

        # 解码音频数据
        try:
            audio_data = base64.b64decode(request.audio_base64)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid base64 audio data: {e}")

        # 导入ASR服务（延迟导入以避免启动时的依赖问题）
        try:
            from ...asr.service import AsrService, AsrConfig
        except ImportError as e:
            raise HTTPException(
                status_code=500,
                detail=f"ASR service not available: {e}. Please install websocket-client.",
            )

        # 创建ASR配置
        asr_config = AsrConfig(
            api_key=api_key,
            language=request.language or "zh",
            enable_server_vad=request.enable_vad if request.enable_vad is not None else True,
        )

        # 创建ASR服务实例
        asr_service = AsrService(config=asr_config)

        # 用于存储结果的变量
        result_transcript = ""
        result_error = None

        def on_transcript(transcript: str):
            nonlocal result_transcript
            result_transcript = transcript

        def on_error(error: str):
            nonlocal result_error
            result_error = error

        # 在后台线程中运行WebSocket连接
        def run_asr():
            asr_service.start(transcript_callback=on_transcript, error_callback=on_error)

        # 启动ASR服务
        loop = asyncio.get_event_loop()
        asr_task = loop.run_in_executor(None, run_asr)

        # 等待连接建立
        await asyncio.sleep(0.5)

        # 发送音频数据
        # 将音频数据分块发送（每次3200字节，约0.1秒的PCM16/16kHz音频）
        chunk_size = 3200
        for i in range(0, len(audio_data), chunk_size):
            chunk = audio_data[i : i + chunk_size]
            asr_service.send_audio_chunk(chunk)
            await asyncio.sleep(0.1)  # 模拟实时采集

        # 提交音频并结束会话
        asr_service.commit_audio()
        asr_service.finish_session()

        # 等待ASR任务完成（最多等待10秒）
        try:
            await asyncio.wait_for(asr_task, timeout=10.0)
        except asyncio.TimeoutError:
            asr_service.stop()
            raise HTTPException(status_code=504, detail="ASR service timeout")

        # 检查是否有错误
        if result_error:
            return AsrTranscriptResponse(
                transcript="", success=False, error=result_error
            )

        # 返回转录结果
        return AsrTranscriptResponse(
            transcript=result_transcript, success=True, error=None
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"ASR transcript failed: {e}", exc_info=True)
        return AsrTranscriptResponse(
            transcript="", success=False, error=str(e)
        )


@router.post("/transcript-file", response_model=AsrTranscriptResponse)
async def transcript_audio_file(
    file: UploadFile = File(...),
    language: str = Form("zh"),
    enable_vad: bool = Form(True),
):
    """Transcribe audio file to text using Qwen ASR service.

    Args:
        file: Audio file (PCM format)
        language: Language code (default: zh)
        enable_vad: Enable server-side VAD (default: True)

    Returns:
        AsrTranscriptResponse with transcript text
    """
    try:
        # 读取文件内容
        audio_data = await file.read()

        # 转换为base64
        audio_base64 = base64.b64encode(audio_data).decode("utf-8")

        # 调用transcript_audio
        request = AsrTranscriptRequest(
            audio_base64=audio_base64, language=language, enable_vad=enable_vad
        )
        return await transcript_audio(request)

    except Exception as e:
        logger.error(f"ASR transcript file failed: {e}", exc_info=True)
        return AsrTranscriptResponse(
            transcript="", success=False, error=str(e)
        )


@router.websocket("/ws")
async def asr_websocket(websocket: WebSocket):
    """WebSocket endpoint for real-time ASR transcription.

    Protocol:
    - Client sends: {"type": "audio", "audio": "<base64-encoded-pcm>"}
    - Client sends: {"type": "stop"} to finish
    - Server sends: {"type": "ready"} when connected
    - Server sends: {"type": "partial_text", "text": "..."} for partial results
    - Server sends: {"type": "final_text", "text": "..."} for final result
    """
    await websocket.accept()

    try:
        # Get API key
        api_key = _get_dashscope_api_key()
        if not api_key:
            await websocket.send_json({
                "type": "error",
                "message": "DASHSCOPE_API_KEY not configured"
            })
            await websocket.close()
            return

        # Import ASR service
        try:
            from ...asr.service import AsrService, AsrConfig
        except ImportError as e:
            await websocket.send_json({
                "type": "error",
                "message": f"ASR service not available: {e}"
            })
            await websocket.close()
            return

        # Get config from settings
        config = load_config()
        language = "zh"
        enable_vad = True
        if hasattr(config, "tools") and hasattr(config.tools, "asr"):
            language = getattr(config.tools.asr, "language", "zh")
            enable_vad = getattr(config.tools.asr, "enable_server_vad", True)

        # Create ASR config
        asr_config = AsrConfig(
            api_key=api_key,
            language=language,
            enable_server_vad=enable_vad,
        )

        # Create ASR service
        asr_service = AsrService(config=asr_config)

        # Variables to store results
        accumulated_text = ""
        asr_error = None

        def on_transcript(transcript: str):
            nonlocal accumulated_text
            accumulated_text = transcript
            # Send final result to frontend
            try:
                if websocket.client_state.value == 1:  # CONNECTED
                    asyncio.run_coroutine_threadsafe(
                        websocket.send_json({
                            "type": "final_text",
                            "text": transcript
                        }),
                        loop
                    )
            except Exception as e:
                logger.debug(f"Failed to send final_text: {e}")

        def on_partial(partial_text: str):
            # Send partial results to frontend
            try:
                if websocket.client_state.value == 1:  # CONNECTED
                    asyncio.run_coroutine_threadsafe(
                        websocket.send_json({
                            "type": "partial_text",
                            "text": partial_text
                        }),
                        loop
                    )
            except Exception as e:
                logger.debug(f"Failed to send partial_text: {e}")

        def on_error(error: str):
            nonlocal asr_error
            asr_error = error

        # Start ASR service in background
        def run_asr():
            asr_service.start(
                transcript_callback=on_transcript,
                partial_callback=on_partial,
                error_callback=on_error
            )

        loop = asyncio.get_event_loop()
        asr_task = loop.run_in_executor(None, run_asr)

        # Wait for connection
        await asyncio.sleep(0.5)

        # Send ready signal
        await websocket.send_json({"type": "ready"})

        # Process messages
        try:
            while True:
                data = await websocket.receive_text()
                message = json.loads(data)

                if message.get("type") == "audio":
                    # Decode and send audio
                    audio_base64 = message.get("audio", "")
                    try:
                        audio_data = base64.b64decode(audio_base64)
                        asr_service.send_audio_chunk(audio_data)
                    except Exception as e:
                        logger.error(f"Failed to process audio chunk: {e}")

                elif message.get("type") == "stop":
                    # Finish session
                    asr_service.commit_audio()
                    asr_service.finish_session()

                    # Wait for result
                    try:
                        await asyncio.wait_for(asr_task, timeout=5.0)
                    except asyncio.TimeoutError:
                        logger.warning("ASR task timeout")

                    # Send final result (check connection state first)
                    if websocket.client_state.value == 1:  # CONNECTED
                        if asr_error:
                            await websocket.send_json({
                                "type": "error",
                                "message": asr_error
                            })
                        else:
                            await websocket.send_json({
                                "type": "final_text",
                                "text": accumulated_text
                            })

                    # Stop ASR service to close DashScope connection
                    asr_service.stop()
                    break

        except WebSocketDisconnect:
            logger.info("Client WebSocket disconnected")
            asr_service.stop()

        except Exception as e:
            logger.error(f"WebSocket error: {e}", exc_info=True)
            # Don't try to send error message if connection is already closed
            if websocket.client_state.value == 1:  # CONNECTED
                try:
                    await websocket.send_json({
                        "type": "error",
                        "message": str(e)
                    })
                except Exception as send_error:
                    logger.debug(f"Failed to send error message: {send_error}")

    except Exception as e:
        logger.error(f"ASR WebSocket failed: {e}", exc_info=True)

    finally:
        # Stop ASR service first
        asr_service.stop()
        # Then close WebSocket
        try:
            if websocket.client_state.value == 1:  # CONNECTED
                await websocket.close()
        except Exception as close_error:
            logger.debug(f"Error closing WebSocket: {close_error}")


@router.websocket("/kws/ws")
async def kws_websocket(websocket: WebSocket):
    """WebSocket endpoint for real-time keyword spotting (wake word detection).

    Protocol:
    - Client sends: {"type": "audio", "audio": "<base64-encoded-pcm>"}
    - Client sends: {"type": "stop"} to stop KWS
    - Server sends: {"type": "ready"} when connected
    - Server sends: {"type": "keyword_detected", "keyword": "..."} when wake word detected
    """
    await websocket.accept()

    kws_service = None

    try:
        # Get sherpa-onnx model paths
        config = load_config()
        kws_config_dict = {}

        if hasattr(config, "tools") and hasattr(config.tools, "kws"):
            kws_config_dict = {
                "tokens": getattr(config.tools.kws, "tokens", ""),
                "encoder": getattr(config.tools.kws, "encoder", ""),
                "decoder": getattr(config.tools.kws, "decoder", ""),
                "joiner": getattr(config.tools.kws, "joiner", ""),
                "keywords_file": getattr(config.tools.kws, "keywords_file", ""),
                "keywords_threshold": getattr(config.tools.kws, "keywords_threshold", 0.25),
            }
        else:
            # 使用默认路径
            base_path = Path(__file__).resolve().parents[4] / "models"
            kws_config_dict = {
                "tokens": str(base_path / "tokens.txt"),
                "encoder": str(base_path / "encoder.onnx"),
                "decoder": str(base_path / "decoder.onnx"),
                "joiner": str(base_path / "joiner.onnx"),
                "keywords_file": str(base_path / "keywords.txt"),
                "keywords_threshold": 0.25,
            }

        # 验证模型文件存在
        for key in ["tokens", "encoder", "decoder", "joiner", "keywords_file"]:
            if not Path(kws_config_dict[key]).is_file():
                await websocket.send_json({
                    "type": "error",
                    "message": f"KWS model file not found: {key}" 
                })
                await websocket.close()
                return

        # Import KWS service
        try:
            from ...kws.service import KwsService, KwsConfig
        except ImportError as e:
            await websocket.send_json({
                "type": "error",
                "message": f"KWS service not available: {e}"
            })
            await websocket.close()
            return

        # Create KWS config
        kws_config = KwsConfig(
            tokens=kws_config_dict["tokens"],
            encoder=kws_config_dict["encoder"],
            decoder=kws_config_dict["decoder"],
            joiner=kws_config_dict["joiner"],
            keywords_file=kws_config_dict["keywords_file"],
            keywords_threshold=kws_config_dict["keywords_threshold"],
        )

        # Create KWS service
        kws_service = KwsService(config=kws_config)

        # Keyword detection callback
        loop = asyncio.get_running_loop()

        def on_keyword(keyword: str):
            try:
                if websocket.client_state == WebSocketState.CONNECTED: 
                    asyncio.run_coroutine_threadsafe(
                        websocket.send_json({
                            "type": "keyword_detected",
                            "keyword": keyword
                        }),
                        loop
                    )
            except Exception as e:
                logger.debug(f"Failed to send keyword_detected: {e}")

        # Start KWS service
        kws_service.start(keyword_callback=on_keyword)

        # Send ready signal
        await websocket.send_json({"type": "ready"})

        # Process messages
        try:
            while True:
                data = await websocket.receive_text()
                message = json.loads(data)

                if message.get("type") == "audio":
                    # Decode and process audio
                    audio_base64 = message.get("audio", "")
                    try:
                        audio_data = base64.b64decode(audio_base64)
                        kws_service.process_audio(audio_data)
                    except Exception as e:
                        logger.error(f"Failed to process audio chunk: {e}")

                elif message.get("type") == "stop":
                    # Stop KWS service
                    kws_service.stop()
                    await websocket.send_json({"type": "stopped"})
                    break

        except WebSocketDisconnect:
            logger.info("KWS client WebSocket disconnected")

        except Exception as e:
            logger.error(f"KWS WebSocket error: {e}", exc_info=True)
            if websocket.client_state.value == 1:  # CONNECTED
                try:
                    await websocket.send_json({
                        "type": "error",
                        "message": str(e)
                    })
                except Exception as send_error:
                    logger.debug(f"Failed to send error message: {send_error}")

    except Exception as e:
        logger.error(f"KWS WebSocket failed: {e}", exc_info=True)

    finally:
        # Stop KWS service
        if kws_service is not None:
            kws_service.stop()
        # Close WebSocket
        try:
            if websocket.client_state.value == 1:  # CONNECTED
                await websocket.close()
        except Exception as close_error:
            logger.debug(f"Error closing KWS WebSocket: {close_error}")
