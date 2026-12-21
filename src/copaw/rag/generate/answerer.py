from __future__ import annotations

from typing import Dict, List, Optional

from copaw.rag.config import RagSettings
from copaw.rag.generate.llm_client import OpenAIChatClient
from copaw.rag.retrieval.retriever import Retriever

from copaw.rag.eval.metrics import detect_lang

_ZH_SYSTEM_PROMPT = (
    "你是一个严格的基于证据的助手，只能使用提供的证据片段回答问题。"
    "如果证据不足或不相关，必须明确说明证据不足，并给出补充信息建议。"
    "回答中必须使用 [C1]、[C2] 等编号引用证据。"
)

_EN_SYSTEM_PROMPT = (
    "You are a strict evidence-grounded assistant. You must answer ONLY using the provided contexts. "
    "If the contexts are insufficient or irrelevant, you must say so explicitly and suggest what "
    "additional information or documents are needed. You MUST cite evidence using [C1], [C2], etc."
)

_ZH_INSUFFICIENT = (
    "未检索到足够证据来回答该问题。"
    "\n建议：提供更具体的关键词、补充相关文档，或扩大检索范围后再试。"
)

_EN_INSUFFICIENT = (
    "Insufficient evidence was retrieved to answer this question."
    "\nSuggestion: provide more specific keywords, add relevant documents, or broaden retrieval and retry."
)


class Answerer:
    def __init__(
        self,
        settings: RagSettings,
        retriever: Retriever,
        client: OpenAIChatClient,
    ) -> None:
        self.settings = settings
        self.retriever = retriever
        self.client = client

    def _build_context(self, results: List[Dict[str, object]]) -> str:
        lines = []
        for idx, item in enumerate(results, start=1):
            lines.append(f"[C{idx}] {item['text']}")
        return "\n\n".join(lines)

    def _default_system_prompt(self, query: str) -> str:
        return _ZH_SYSTEM_PROMPT if detect_lang(query) == "zh" else _EN_SYSTEM_PROMPT

    def _insufficient_template(self, query: str) -> str:
        return _ZH_INSUFFICIENT if detect_lang(query) == "zh" else _EN_INSUFFICIENT

    def answer(
        self,
        query: str,
        top_k: Optional[int] = None,
        filters: Optional[Dict[str, object]] = None,
        system_prompt: Optional[str] = None,
        llm_model: Optional[str] = None,
        max_tokens: Optional[int] = None,
        retrieval_results: Optional[List[Dict[str, object]]] = None,
    ) -> Dict[str, object]:
        if retrieval_results is None:
            results = self.retriever.retrieve(query, top_k=top_k, filters=filters)
        else:
            results = retrieval_results
        retrieval_query = query

        if not results or float(results[0].get("score", 0.0)) < self.settings.similarity_threshold:
            return {
                "answer": self._insufficient_template(query),
                "citations": [],
                "retrieval_query": retrieval_query,
                "used_context": None,
                "llm_latency": None,
            }

        context_text = self._build_context(results)
        lang = detect_lang(query)
        if lang == "zh":
            prompt = (
                f"问题: {query}\n\n"
                f"证据:\n{context_text}\n\n"
                "请严格基于证据回答，并在回答中标注引用编号，如 [C1]。"
            )
        else:
            prompt = (
                f"Question: {query}\n\n"
                f"Contexts:\n{context_text}\n\n"
                "Answer strictly based on the contexts and cite like [C1]."
            )

        messages = [
            {"role": "system", "content": system_prompt or self._default_system_prompt(query)},
            {"role": "user", "content": prompt},
        ]

        content, latency = self.client.chat(
            model=llm_model or self.settings.llm_model,
            messages=messages,
            temperature=self.settings.llm_temperature,
            max_tokens=max_tokens or self.settings.llm_max_tokens,
        )

        citations = [
            {
                "doc_id": item["doc_id"],
                "chunk_id": item["chunk_id"],
                "source_path": item["source_path"],
                "score": float(item["score"]),
                "line_start": item.get("line_start"),
                "line_end": item.get("line_end"),
            }
            for item in results
        ]

        return {
            "answer": content,
            "citations": citations,
            "retrieval_query": retrieval_query,
            "used_context": context_text,
            "llm_latency": latency,
        }
