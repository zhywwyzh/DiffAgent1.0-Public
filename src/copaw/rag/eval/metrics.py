from __future__ import annotations

import re
from collections import Counter
from typing import Iterable, List

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_PUNCT_RE = re.compile(r"[^\w\u4e00-\u9fff]+", flags=re.UNICODE)


def has_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text or ""))


def detect_lang(text: str) -> str:
    """
    Very lightweight language detector for our use-case.
    Returns: "zh" if contains CJK, else "en".
    """
    return "zh" if has_cjk(text) else "en"


def normalize_text(text: str) -> str:
    cleaned = (text or "").lower().strip()
    cleaned = _PUNCT_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def normalize_for_contains(text: str) -> str:
    return normalize_text(text)


def is_technical_phrase(phrase: str) -> bool:
    """
    Heuristic: phrases with lots of symbols are often technical tokens (URLs, paths,
    code identifiers, params). For these, aggressive punctuation normalization can
    destroy meaning, so we prefer raw substring matching.
    """
    p = (phrase or "").strip()
    if not p:
        return False
    lower = p.lower()
    if lower.startswith(("http://", "https://")):
        return True
    if any(x in p for x in ("/", "\\", "::", "#", "@", "=", "*", "`")):
        return True
    if re.search(r"\.(md|txt|json|jsonl|yaml|yml|py|cpp|h|hpp|c|sh)\b", lower):
        return True
    if re.search(r"[A-Z]{2,}|[_\-]{2,}|\d", p) and re.search(r"[_\-]", p):
        return True
    return False


def contains_phrase(text: str, phrase: str) -> bool:
    """
    Robust contains for mixed zh/en technical docs.
    - For technical phrases: raw case-insensitive contains on original text.
    - Otherwise: normalized contains.
    """
    if not phrase or not str(phrase).strip():
        return False

    phrase_s = str(phrase).strip()
    text_s = str(text or "")

    if is_technical_phrase(phrase_s):
        return phrase_s.lower() in text_s.lower()

    phrase_norm = normalize_text(phrase_s)
    if not phrase_norm:
        return False
    text_norm = normalize_text(text_s)
    return phrase_norm in text_norm


def contains_normalized(normalized_text: str, phrase: str) -> bool:
    """
    Backward-compatible API (kept for existing callers).
    Prefer contains_phrase(text, phrase) for new code.
    """
    phrase_norm = normalize_text(phrase)
    if not phrase_norm:
        return False
    return phrase_norm in (normalized_text or "")


def tokenize(text: str) -> List[str]:
    normalized = normalize_text(text)
    if not normalized:
        return []
    if " " not in normalized:
        return [ch for ch in normalized if not ch.isspace()]

    tokens: List[str] = []
    for token in normalized.split():
        if _CJK_RE.search(token):
            tokens.extend([ch for ch in token if not ch.isspace()])
        else:
            tokens.append(token)
    return tokens


def exact_match(prediction: str, gold: str) -> float:
    return 1.0 if normalize_text(prediction) == normalize_text(gold) else 0.0


def token_f1(prediction: str, gold: str) -> float:
    pred_tokens = tokenize(prediction)
    gold_tokens = tokenize(gold)
    if not pred_tokens and not gold_tokens:
        return 1.0
    if not pred_tokens or not gold_tokens:
        return 0.0

    common = Counter(pred_tokens) & Counter(gold_tokens)
    num_same = sum(common.values())
    if num_same == 0:
        return 0.0
    precision = num_same / len(pred_tokens)
    recall = num_same / len(gold_tokens)
    return 2 * precision * recall / (precision + recall)


def hit_at_k(retrieved: List[str], gold: Iterable[str], k: int) -> float:
    gold_set = set(gold)
    if not gold_set:
        return 0.0
    top_k = retrieved[:k]
    return 1.0 if any(item in gold_set for item in top_k) else 0.0


def recall_at_k(retrieved: List[str], gold: Iterable[str], k: int) -> float:
    gold_set = set(gold)
    if not gold_set:
        return 0.0
    top_k = set(retrieved[:k])
    return len(top_k & gold_set) / len(gold_set)


def mrr_at_k(retrieved: List[str], gold: Iterable[str], k: int) -> float:
    gold_set = set(gold)
    if not gold_set:
        return 0.0
    for idx, item in enumerate(retrieved[:k], start=1):
        if item in gold_set:
            return 1.0 / idx
    return 0.0
