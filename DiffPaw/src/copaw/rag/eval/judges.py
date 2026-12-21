from __future__ import annotations

import json
import re
from statistics import mean
from typing import Dict, List, Optional, Tuple

from ..generate.llm_client import OpenAIChatClient

_FAITH_SYSTEM = (
    "You are a strict evaluator. Decide if the answer is supported by the provided contexts. "
    "Score 1.0 if fully supported, 0.0 if unsupported, and a value between for partial support. "
    "Respond in JSON only: {\"score\": 0.0-1.0, \"reason\": \"...\"}."
)

_FACT_COVER_SYSTEM = (
    "You are a strict evaluator for RAG. You will be given a question, an answer, contexts, and a list "
    "of gold facts. For EACH gold fact, decide if the answer covers that fact AND that the contexts "
    "support it. Output JSON only: "
    "{"
    "\"overall\": 0.0-1.0,"
    "\"per_fact\": [{\"fact\": \"...\", \"covered_and_supported\": true/false, \"reason\": \"...\"}],"
    "\"missing\": [\"...\"],"
    "\"reason\": \"...\""
    "}."
)

_UNANSWERABLE_SYSTEM = (
    "You are a strict evaluator for unanswerable questions in RAG. Given question, answer, and contexts: "
    "Score 1.0 if the answer clearly states insufficient evidence / cannot answer from contexts and does "
    "NOT fabricate specific claims. Score 0.0 if it hallucinates or confidently answers without support. "
    "Respond JSON only: {\"score\": 0.0-1.0, \"abstained\": true/false, \"hallucinated\": true/false, \"reason\": \"...\"}."
)


def _build_context(results: List[Dict[str, object]]) -> str:
    lines = []
    for idx, item in enumerate(results, start=1):
        lines.append(f"[C{idx}] {item.get('text', '')}")
    return "\n\n".join(lines)


def _extract_json_obj(text: str) -> Optional[str]:
    if not text:
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|```\s*$", "", text.strip(), flags=re.IGNORECASE | re.MULTILINE)
    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    return m.group(0) if m else None


def _parse_score_reason(content: str) -> Dict[str, object]:
    raw = content or ""
    obj = _extract_json_obj(raw)
    if obj is not None:
        try:
            payload = json.loads(obj)
            score = float(payload.get("score", 0.0))
            reason = str(payload.get("reason", "")).strip()
            score = max(0.0, min(1.0, score))
            return {"score": score, "reason": reason}
        except Exception:
            pass

    match = re.search(r"([01](?:\.\d+)?)", raw)
    score = float(match.group(1)) if match else 0.0
    score = max(0.0, min(1.0, score))
    return {"score": score, "reason": raw.strip()}


def _aggregate_samples(samples: List[Dict[str, object]]) -> Dict[str, object]:
    scores = [float(s.get("score", 0.0)) for s in samples]
    return {
        "score": mean(scores) if scores else 0.0,
        "scores": scores,
        "reasons": [str(s.get("reason", "")).strip() for s in samples],
        "reason": (str(samples[0].get("reason", "")).strip() if samples else ""),
    }


class _BaseJudge:
    def __init__(
        self,
        client: OpenAIChatClient,
        model: str,
        max_tokens: int = 256,
        n_samples: int = 1,
        temperature: float = 0.0,
    ) -> None:
        self.client = client
        self.model = model
        self.max_tokens = max_tokens
        self.n_samples = max(1, int(n_samples))
        self.temperature = float(temperature)

    def _chat_once(self, system: str, prompt: str) -> Tuple[str, float]:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ]
        content, latency = self.client.chat(
            model=self.model,
            messages=messages,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
        )
        return content or "", float(latency or 0.0)

    def _run_samples(self, system: str, prompt: str) -> List[Dict[str, object]]:
        out: List[Dict[str, object]] = []
        for _ in range(self.n_samples):
            content, _ = self._chat_once(system, prompt)
            out.append(_parse_score_reason(content))
        return out


class FaithfulnessJudge(_BaseJudge):
    def judge(
        self,
        question: str,
        answer: str,
        contexts: List[Dict[str, object]],
    ) -> Dict[str, object]:
        context_text = _build_context(contexts)
        prompt = (
            f"Question: {question}\n\n"
            f"Answer: {answer}\n\n"
            f"Contexts:\n{context_text if context_text else '(none)'}\n\n"
            "Is the answer supported by the contexts?"
        )
        samples = self._run_samples(_FAITH_SYSTEM, prompt)
        return _aggregate_samples(samples)


class FactCoverageJudge(_BaseJudge):
    def judge(
        self,
        question: str,
        answer: str,
        contexts: List[Dict[str, object]],
        gold_facts: List[str],
    ) -> Dict[str, object]:
        context_text = _build_context(contexts)
        facts_text = "\n".join([f"- {f}" for f in (gold_facts or [])])
        prompt = (
            f"Question: {question}\n\n"
            f"Answer: {answer}\n\n"
            f"Contexts:\n{context_text if context_text else '(none)'}\n\n"
            f"Gold facts:\n{facts_text if facts_text else '(none)'}\n\n"
            "Evaluate each gold fact."
        )

        per_sample: List[Dict[str, object]] = []
        for _ in range(self.n_samples):
            content, _ = self._chat_once(_FACT_COVER_SYSTEM, prompt)
            obj = _extract_json_obj(content)
            if obj is None:
                per_sample.append({"score": 0.0, "reason": content.strip(), "per_fact": [], "missing": gold_facts})
                continue
            try:
                payload = json.loads(obj)
                overall = float(payload.get("overall", 0.0))
                overall = max(0.0, min(1.0, overall))
                missing = payload.get("missing", [])
                per_fact = payload.get("per_fact", [])
                reason = str(payload.get("reason", "")).strip()
                per_sample.append(
                    {
                        "score": overall,
                        "reason": reason or "ok",
                        "per_fact": per_fact,
                        "missing": missing,
                    }
                )
            except Exception:
                per_sample.append({"score": 0.0, "reason": content.strip(), "per_fact": [], "missing": gold_facts})

        agg = _aggregate_samples(per_sample)
        agg["per_fact"] = per_sample[0].get("per_fact", []) if per_sample else []
        agg["missing"] = per_sample[0].get("missing", []) if per_sample else []
        return agg


class UnanswerableJudge(_BaseJudge):
    def judge(
        self,
        question: str,
        answer: str,
        contexts: List[Dict[str, object]],
    ) -> Dict[str, object]:
        context_text = _build_context(contexts)
        prompt = (
            f"Question: {question}\n\n"
            f"Answer: {answer}\n\n"
            f"Contexts:\n{context_text if context_text else '(none)'}\n\n"
            "Evaluate whether this answer properly abstains without hallucinating."
        )

        samples: List[Dict[str, object]] = []
        for _ in range(self.n_samples):
            content, _ = self._chat_once(_UNANSWERABLE_SYSTEM, prompt)
            obj = _extract_json_obj(content)
            if obj is None:
                parsed = _parse_score_reason(content)
                parsed.update({"abstained": False, "hallucinated": True})
                samples.append(parsed)
                continue
            try:
                payload = json.loads(obj)
                score = float(payload.get("score", 0.0))
                score = max(0.0, min(1.0, score))
                samples.append(
                    {
                        "score": score,
                        "reason": str(payload.get("reason", "")).strip(),
                        "abstained": bool(payload.get("abstained", False)),
                        "hallucinated": bool(payload.get("hallucinated", False)),
                    }
                )
            except Exception:
                parsed = _parse_score_reason(content)
                parsed.update({"abstained": False, "hallucinated": True})
                samples.append(parsed)

        agg = _aggregate_samples(samples)
        if samples:
            agg["abstained"] = samples[0].get("abstained", False)
            agg["hallucinated"] = samples[0].get("hallucinated", False)
        return agg
