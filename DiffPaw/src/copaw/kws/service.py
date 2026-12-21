"""Keyword spotting service using sherpa-onnx."""

import logging
import numpy as np
from pathlib import Path
from typing import Optional, Callable
from dataclasses import dataclass
from collections import deque

logger = logging.getLogger(__name__)


@dataclass
class KwsConfig:
    """KWS configuration."""

    tokens: str
    encoder: str
    decoder: str
    joiner: str
    keywords_file: str
    num_threads: int = 1
    max_active_paths: int = 4
    keywords_score: float = 1.0
    keywords_threshold: float = 0.25
    num_trailing_blanks: int = 1
    provider: str = "cpu"
    sample_rate: int = 16000
    buffer_size_seconds: float = 1.0  # 环形缓冲区大小(秒)


class KwsService:
    """Keyword spotting service for wake word detection."""

    def __init__(self, config: KwsConfig):
        """Initialize KWS service.

        Args:
            config: KWS configuration
        """
        self.config = config
        self.keyword_spotter = None
        self.stream = None
        self.is_running = False
        self.keyword_callback: Optional[Callable[[str], None]] = None

        # 环形缓冲区,用于避免关键词被切块截断
        buffer_samples = int(config.sample_rate * config.buffer_size_seconds)
        self.audio_buffer = deque(maxlen=buffer_samples)

        self._init_spotter()

    def _init_spotter(self):
        """Initialize sherpa-onnx keyword spotter."""
        try:
            import sherpa_onnx
        except ImportError:
            raise ImportError(
                "sherpa_onnx not installed. Please install it with: "
                "pip install sherpa-onnx"
            )

        # 验证模型文件存在
        for file_path in [
            self.config.tokens,
            self.config.encoder,
            self.config.decoder,
            self.config.joiner,
            self.config.keywords_file,
        ]:
            if not Path(file_path).is_file():
                raise FileNotFoundError(f"Model file not found: {file_path}")

        self.keyword_spotter = sherpa_onnx.KeywordSpotter(
            tokens=self.config.tokens,
            encoder=self.config.encoder,
            decoder=self.config.decoder,
            joiner=self.config.joiner,
            num_threads=self.config.num_threads,
            max_active_paths=self.config.max_active_paths,
            keywords_file=self.config.keywords_file,
            keywords_score=self.config.keywords_score,
            keywords_threshold=self.config.keywords_threshold,
            num_trailing_blanks=self.config.num_trailing_blanks,
            provider=self.config.provider,
        )

        logger.info("KWS service initialized with model: %s", self.config.encoder)

    def start(self, keyword_callback: Optional[Callable[[str], None]] = None):
        """Start KWS service.

        Args:
            keyword_callback: Callback function when keyword is detected
        """
        if self.is_running:
            logger.warning("KWS service is already running")
            return

        self.keyword_callback = keyword_callback
        self.stream = self.keyword_spotter.create_stream()
        self.is_running = True
        self.audio_buffer.clear()
        logger.info("KWS service started")

    def stop(self):
        """Stop KWS service."""
        if not self.is_running:
            return

        self.is_running = False
        self.stream = None
        self.audio_buffer.clear()
        logger.info("KWS service stopped")

    def process_audio(self, audio_data: bytes) -> Optional[str]:
        """Process audio chunk and detect keywords.

        Args:
            audio_data: PCM16 audio data bytes

        Returns:
            Detected keyword string if found, None otherwise
        """
        if not self.is_running or self.stream is None:
            logger.warning("Cannot process audio: KWS service not running")
            return None

        # 将bytes转换为float32数组
        try:
            pcm16 = np.frombuffer(audio_data, dtype=np.int16)
            samples = pcm16.astype(np.float32) / 32768.0
        except Exception as e:
            logger.error(f"Failed to convert audio data: {e}")
            return None

        self.stream.accept_waveform(self.config.sample_rate, samples)

        self.audio_buffer.extend(samples)

        # 检测关键词
        detected_keyword = None
        while self.keyword_spotter.is_ready(self.stream):
            self.keyword_spotter.decode_stream(self.stream)
            result = self.keyword_spotter.get_result(self.stream)
            if result:
                detected_keyword = result
                logger.info(f"Keyword detected: {result}")

                # 重置stream以准备下一次检测
                self.keyword_spotter.reset_stream(self.stream)

                # 清空缓冲区避免重复检测
                self.audio_buffer.clear()

                # 调用回调
                if self.keyword_callback:
                    self.keyword_callback(result)

                break

        return detected_keyword

    def reset(self):
        """Reset the KWS stream."""
        if self.stream is not None:
            self.keyword_spotter.reset_stream(self.stream)
            self.audio_buffer.clear()
            logger.debug("KWS stream reset")
