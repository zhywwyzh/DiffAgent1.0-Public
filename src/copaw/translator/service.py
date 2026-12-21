# -*- coding: utf-8 -*-
"""Translation service using Youdao LLM Translator."""

import logging
from typing import Optional

from .main import YouDaoLLMTranslator

logger = logging.getLogger(__name__)

_translator_instance: Optional[YouDaoLLMTranslator] = None


def _get_translator() -> YouDaoLLMTranslator:
    """Get or create translator instance from config."""
    global _translator_instance

    if _translator_instance is not None:
        return _translator_instance

    try:
        from ..config.utils import load_config
        config = load_config()
        app_key = config.translator.youdao.app_key
        app_secret = config.translator.youdao.app_secret

        if not app_key or not app_secret:
            raise ValueError("Youdao translator app_key or app_secret not configured")

        _translator_instance = YouDaoLLMTranslator(app_key, app_secret)
        return _translator_instance
    except Exception as e:
        logger.error(f"Failed to initialize translator: {e}")
        raise


def translate_texts(
    texts: list[str],
    from_lang: str = "zh-CHS",
    to_lang: str = "en",
) -> list[str]:
    """
    Translate multiple texts using Youdao LLM Translator.

    Translates each text individually to avoid separator issues.

    :param texts: List of texts to translate
    :param from_lang: Source language (default: zh-CHS)
    :param to_lang: Target language (default: en)
    :return: List of translated texts
    """
    if not texts:
        return []

    translator = _get_translator()
    result = []

    for text in texts:
        if not text.strip():
            result.append(text)
            continue

        try:
            # Collect full translation result from stream
            translated_text = ""
            for stream_result in translator.translate_stream(
                text=text,
                from_lang=from_lang,
                to_lang=to_lang,
                stream_type="full",
            ):
                if isinstance(stream_result, str) and stream_result.startswith("data:"):
                    import json
                    json_part = stream_result[5:].strip()
                    json_result = json.loads(json_part)
                    if json_result.get("successful", False):
                        data = json_result.get("data", {})
                        trans_full = data.get("transFull", "")
                        if trans_full:
                            translated_text = trans_full

            if translated_text:
                result.append(translated_text.strip())
            else:
                logger.warning(f"Translation returned empty result for: {text[:50]}")
                result.append(text)

        except Exception as e:
            logger.error(f"Translation failed for text: {text[:50]}, error: {e}")
            result.append(text)

    return result
