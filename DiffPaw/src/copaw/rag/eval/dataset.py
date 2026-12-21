from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List


def load_jsonl(path: str) -> List[Dict[str, object]]:
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Dataset not found: {path}")

    dataset: List[Dict[str, object]] = []
    with file_path.open("r", encoding="utf-8") as handle:
        for idx, line in enumerate(handle, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                record = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON at line {idx}: {exc}") from exc

            if "id" not in record or "question" not in record:
                raise ValueError(f"Missing id or question at line {idx}")

            answerability = record.get("answerability")
            record["answerability"] = (
                str(answerability) if answerability is not None else "answerable"
            )

            gold_doc_ids = record.get("gold_doc_ids")
            if gold_doc_ids is None:
                gold_doc_ids = []
            elif isinstance(gold_doc_ids, str):
                gold_doc_ids = [gold_doc_ids]
            else:
                gold_doc_ids = [str(item) for item in gold_doc_ids]
            record["gold_doc_ids"] = gold_doc_ids

            gold_facts = record.get("gold_facts")
            if gold_facts is None:
                gold_facts = []
            elif isinstance(gold_facts, str):
                gold_facts = [gold_facts]
            else:
                gold_facts = [str(item) for item in gold_facts]
            record["gold_facts"] = gold_facts

            gold_answer = record.get("gold_answer")
            record["gold_answer"] = str(gold_answer) if gold_answer is not None else ""

            must_include = record.get("must_include")
            if must_include is None:
                must_include = []
            elif isinstance(must_include, str):
                must_include = [must_include]
            else:
                must_include = [str(item) for item in must_include]
            record["must_include"] = must_include

            must_not_include = record.get("must_not_include")
            if must_not_include is None:
                must_not_include = []
            elif isinstance(must_not_include, str):
                must_not_include = [must_not_include]
            else:
                must_not_include = [str(item) for item in must_not_include]
            record["must_not_include"] = must_not_include

            evidence_spans = record.get("evidence_spans")
            if evidence_spans is None:
                evidence_spans = []
            elif isinstance(evidence_spans, dict):
                evidence_spans = [evidence_spans]
            elif not isinstance(evidence_spans, list):
                evidence_spans = []
            record["evidence_spans"] = evidence_spans

            dataset.append(record)

    return dataset
