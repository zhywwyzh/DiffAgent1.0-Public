"""ASR service using Qwen3 ASR Flash Realtime model."""

import os
import time
import json
import base64
import logging
from typing import Optional, Callable
from dataclasses import dataclass

import websocket

logger = logging.getLogger(__name__)


@dataclass
class AsrConfig:
    """ASR configuration."""

    api_key: str
    model: str = "qwen3-asr-flash-realtime"
    base_url: str = "wss://dashscope.aliyuncs.com/api-ws/v1/realtime"
    sample_rate: int = 16000
    input_audio_format: str = "pcm"
    language: str = "zh"
    enable_server_vad: bool = True
    vad_threshold: float = 0.0
    vad_silence_duration_ms: int = 400


class AsrService:
    """ASR service for real-time speech recognition."""

    def __init__(self, config: Optional[AsrConfig] = None):
        """Initialize ASR service.

        Args:
            config: ASR configuration. If None, will use environment variables.
        """
        if config is None:
            api_key = os.environ.get("DASHSCOPE_API_KEY", "")
            if not api_key:
                raise ValueError("DASHSCOPE_API_KEY environment variable is required")
            config = AsrConfig(api_key=api_key)

        self.config = config
        self.ws: Optional[websocket.WebSocketApp] = None
        self.is_running = False
        self.transcript_callback: Optional[Callable[[str], None]] = None
        self.partial_callback: Optional[Callable[[str], None]] = None
        self.error_callback: Optional[Callable[[str], None]] = None
        self.final_transcript = ""

    def _build_session_update_event(self) -> dict:
        """Build session update event."""
        event = {
            "event_id": f"event_{int(time.time() * 1000)}",
            "type": "session.update",
            "session": {
                "modalities": ["text"],
                "input_audio_format": self.config.input_audio_format,
                "sample_rate": self.config.sample_rate,
                "input_audio_transcription": {"language": self.config.language},
            },
        }

        if self.config.enable_server_vad:
            event["session"]["turn_detection"] = {
                "type": "server_vad",
                "threshold": self.config.vad_threshold,
                "silence_duration_ms": self.config.vad_silence_duration_ms,
            }
        else:
            event["session"]["turn_detection"] = None

        return event

    def _on_open(self, ws):
        """Handle WebSocket connection opened."""
        logger.info("ASR WebSocket connected")
        session_event = self._build_session_update_event()
        ws.send(json.dumps(session_event))
        logger.debug(f"Sent session update: {json.dumps(session_event, indent=2)}")

    def _on_message(self, ws, message):
        """Handle WebSocket message received."""
        try:
            data = json.loads(message)
            logger.debug(f"Received event: {json.dumps(data, ensure_ascii=False, indent=2)}")

            event_type = data.get("type")

            if event_type == "conversation.item.input_audio_transcription.text":
                text = data.get("text", "")
                stash = data.get("stash", "")
                partial_text = text + stash
                logger.info(f"Partial transcript: {partial_text}")
                if self.partial_callback:
                    self.partial_callback(partial_text)

            elif event_type == "conversation.item.input_audio_transcription.completed":
                transcript = data.get("transcript", "")
                self.final_transcript = transcript
                logger.info(f"Final transcript: {transcript}")
                if self.transcript_callback:
                    self.transcript_callback(transcript)

            elif event_type == "session.finished":
                self.is_running = False
                ws.close()

        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse message: {message}, error: {e}")
            if self.error_callback:
                self.error_callback(f"Failed to parse message: {e}")

    def _on_error(self, ws, error):
        """Handle WebSocket error."""
        logger.error(f"ASR WebSocket error: {error}")
        if self.error_callback:
            self.error_callback(str(error))

    def _on_close(self, ws, close_status_code, close_msg):
        """Handle WebSocket connection closed."""
        logger.info(f"ASR WebSocket closed: {close_status_code} - {close_msg}")
        self.is_running = False

    def send_audio_chunk(self, audio_data: bytes):
        """Send audio chunk to ASR service.

        Args:
            audio_data: PCM audio data bytes
        """
        if not self.ws or not self.is_running:
            logger.warning("Cannot send audio: WebSocket not connected")
            return

        encoded_data = base64.b64encode(audio_data).decode("utf-8")
        event = {
            "event_id": f"event_{int(time.time() * 1000)}",
            "type": "input_audio_buffer.append",
            "audio": encoded_data,
        }
        self.ws.send(json.dumps(event))
        logger.debug(f"Sent audio chunk: {len(audio_data)} bytes")

    def commit_audio(self):
        """Commit audio buffer (for non-VAD mode)."""
        if not self.ws or not self.is_running:
            logger.warning("Cannot commit audio: WebSocket not connected")
            return

        if not self.config.enable_server_vad:
            commit_event = {
                "event_id": f"event_{int(time.time() * 1000)}",
                "type": "input_audio_buffer.commit",
            }
            self.ws.send(json.dumps(commit_event))
            logger.debug("Committed audio buffer")

    def finish_session(self):
        """Finish ASR session."""
        if not self.ws or not self.is_running:
            logger.warning("Cannot finish session: WebSocket not connected")
            return

        finish_event = {
            "event_id": f"event_{int(time.time() * 1000)}",
            "type": "session.finish",
        }
        self.ws.send(json.dumps(finish_event))
        logger.debug("Sent session finish event")

    def start(
        self,
        transcript_callback: Optional[Callable[[str], None]] = None,
        partial_callback: Optional[Callable[[str], None]] = None,
        error_callback: Optional[Callable[[str], None]] = None,
    ):
        """Start ASR service.

        Args:
            transcript_callback: Callback function for final transcript
            partial_callback: Callback function for partial/streaming transcript
            error_callback: Callback function for errors
        """
        if self.is_running:
            logger.warning("ASR service is already running")
            return

        self.transcript_callback = transcript_callback
        self.partial_callback = partial_callback
        self.error_callback = error_callback
        self.final_transcript = ""
        self.is_running = True

        url = f"{self.config.base_url}?model={self.config.model}"
        headers = [f"Authorization: Bearer {self.config.api_key}", "OpenAI-Beta: realtime=v1"]

        self.ws = websocket.WebSocketApp(
            url,
            header=headers,
            on_open=self._on_open,
            on_message=self._on_message,
            on_error=self._on_error,
            on_close=self._on_close,
        )

        logger.info(f"Starting ASR WebSocket connection to {url}")
        self.ws.run_forever()

    def stop(self):
        """Stop ASR service."""
        if not self.is_running:
            return

        self.is_running = False
        if self.ws:
            self.ws.close()
            self.ws = None

        logger.info("ASR service stopped")
