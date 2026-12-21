from __future__ import annotations

import time
from typing import List, Optional

try:  # pragma: no cover - optional dependency
    from openai import OpenAI
except ImportError as exc:  # pragma: no cover - optional dependency
    OpenAI = None
    _OPENAI_IMPORT_ERROR = exc


class OpenAIChatClient:
    def __init__(self, base_url: str, api_key: str) -> None:
        if OpenAI is None:  # pragma: no cover - optional dependency
            raise RuntimeError(
                "openai is required for RAG generation. Install with "
                "`pip install 'copaw[rag]'`.",
            ) from _OPENAI_IMPORT_ERROR
        self.client = OpenAI(base_url=base_url, api_key=api_key)

    def chat(
        self,
        model: str,
        messages: List[dict],
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
    ) -> tuple[str, float]:
        start = time.time()
        response = self.client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        content = response.choices[0].message.content or ""
        latency = time.time() - start
        return content, latency
