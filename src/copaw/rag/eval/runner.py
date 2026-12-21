from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from tqdm import tqdm

from ..config import get_rag_settings
from ..generate.llm_client import OpenAIChatClient
from ..service import get_rag_service
from .dataset import load_jsonl
from .judges import FaithfulnessJudge, FactCoverageJudge, UnanswerableJudge
from .metrics import (
    contains_phrase,
    exact_match,
    hit_at_k,
    mrr_at_k,
    recall_at_k,
    token_f1,
    detect_lang,
)


def _parse_bool(value: str) -> bool:
    if isinstance(value, bool):
        return value
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "y", "on"}:
        return True
    if normalized in {"0", "false", "no", "n", "off"}:
        return False
    raise argparse.ArgumentTypeError(f"Invalid boolean value: {value}")


class _SummaryAccumulator:
    def __init__(self) -> None:
        self.count = 0
        self.with_gold_docs = 0
        self.sum_hit1 = 0.0
        self.sum_hit3 = 0.0
        self.sum_hit5 = 0.0
        self.sum_recall = 0.0
        self.sum_mrr = 0.0

        self.with_gold_text = 0
        self.sum_em = 0.0
        self.sum_f1 = 0.0

        self.with_gold_facts = 0
        self.sum_fact_coverage = 0.0

        self.with_must_include = 0
        self.sum_must_include_rate = 0.0
        self.sum_must_include_all = 0.0

        self.with_must_not_include = 0
        self.sum_must_not_include_ok = 0.0

        self.with_faith_judge = 0
        self.sum_faith = 0.0

        self.with_fact_judge = 0
        self.sum_fact_judge = 0.0

        self.with_unanswerable_judge = 0
        self.sum_unanswerable = 0.0

    def update(self, record: Dict[str, object]) -> None:
        self.count += 1

        if record.get("retrieval_evaluable"):
            self.with_gold_docs += 1
            self.sum_hit1 += float(record.get("hit@1", 0.0))
            self.sum_hit3 += float(record.get("hit@3", 0.0))
            self.sum_hit5 += float(record.get("hit@5", 0.0))
            self.sum_recall += float(record.get("recall@k", 0.0))
            self.sum_mrr += float(record.get("mrr@k", 0.0))

        if "em" in record:
            self.with_gold_text += 1
            self.sum_em += float(record.get("em", 0.0))
            self.sum_f1 += float(record.get("f1", 0.0))

        if "fact_coverage" in record:
            self.with_gold_facts += 1
            self.sum_fact_coverage += float(record.get("fact_coverage", 0.0))

        if "must_include_rate" in record:
            self.with_must_include += 1
            self.sum_must_include_rate += float(record.get("must_include_rate", 0.0))
            self.sum_must_include_all += float(record.get("must_include_all", 0.0))

        if "must_not_include_ok" in record:
            self.with_must_not_include += 1
            self.sum_must_not_include_ok += float(record.get("must_not_include_ok", 0.0))

        faith = record.get("faithfulness")
        if isinstance(faith, dict) and "score" in faith:
            self.with_faith_judge += 1
            self.sum_faith += float(faith.get("score", 0.0))

        factj = record.get("fact_judge")
        if isinstance(factj, dict) and "score" in factj:
            self.with_fact_judge += 1
            self.sum_fact_judge += float(factj.get("score", 0.0))

        unj = record.get("unanswerable_judge")
        if isinstance(unj, dict) and "score" in unj:
            self.with_unanswerable_judge += 1
            self.sum_unanswerable += float(unj.get("score", 0.0))

    def as_dict(self) -> Dict[str, object]:
        def _mean(total: float, denom: int) -> float:
            return total / denom if denom else 0.0

        return {
            "count": self.count,
            "with_gold_doc_ids": self.with_gold_docs,
            "hit@1": _mean(self.sum_hit1, self.with_gold_docs),
            "hit@3": _mean(self.sum_hit3, self.with_gold_docs),
            "hit@5": _mean(self.sum_hit5, self.with_gold_docs),
            "recall@k": _mean(self.sum_recall, self.with_gold_docs),
            "mrr@k": _mean(self.sum_mrr, self.with_gold_docs),

            "with_gold_text": self.with_gold_text,
            "em": _mean(self.sum_em, self.with_gold_text),
            "f1": _mean(self.sum_f1, self.with_gold_text),

            "with_gold_facts": self.with_gold_facts,
            "fact_coverage": _mean(self.sum_fact_coverage, self.with_gold_facts),

            "with_must_include": self.with_must_include,
            "must_include_rate": _mean(self.sum_must_include_rate, self.with_must_include),
            "must_include_all": _mean(self.sum_must_include_all, self.with_must_include),

            "with_must_not_include": self.with_must_not_include,
            "must_not_include_ok": _mean(self.sum_must_not_include_ok, self.with_must_not_include),

            "with_faithfulness_judge": self.with_faith_judge,
            "faithfulness": _mean(self.sum_faith, self.with_faith_judge),

            "with_fact_judge": self.with_fact_judge,
            "fact_judge": _mean(self.sum_fact_judge, self.with_fact_judge),

            "with_unanswerable_judge": self.with_unanswerable_judge,
            "unanswerable_judge": _mean(self.sum_unanswerable, self.with_unanswerable_judge),
        }


def _build_retrieved(results: List[Dict[str, object]]) -> List[Dict[str, object]]:
    return [
        {
            "doc_id": item.get("doc_id"),
            "score": float(item.get("score", 0.0)),
            "chunk_id": item.get("chunk_id"),
        }
        for item in results
    ]


def _llm_only_answer(
    client: OpenAIChatClient,
    model: str,
    question: str,
    max_tokens: int,
    temperature: float,
) -> str:
    lang = detect_lang(question)
    if lang == "zh":
        sys = "你是一个谨慎的助手。如果你不知道或缺少信息，请直接说不知道，不要编造。"
        user = f"问题: {question}\n\n请尽量回答。如果不确定请说明不确定。"
    else:
        sys = "You are a careful assistant. If you are unsure or lack info, say so and do not fabricate."
        user = f"Question: {question}\n\nAnswer as best you can. If unsure, say you are unsure."
    content, _ = client.chat(
        model=model,
        messages=[{"role": "system", "content": sys}, {"role": "user", "content": user}],
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return content or ""


def run_eval(
    dataset_path: str,
    k: int,
    out_path: str,
    summary_path: str,
    mode: str,
    with_gen: bool,
    with_judge: bool,
    with_fact_judge: bool,
    with_unanswerable_judge: bool,
    judge_samples: int,
    judge_temperature: float,
) -> None:
    dataset = load_jsonl(dataset_path)
    service = get_rag_service()
    settings = get_rag_settings()
    effective_k = min(k, settings.top_k_max)

    client = OpenAIChatClient(settings.llm_base_url, settings.llm_api_key)

    faith_judge = (
        FaithfulnessJudge(client, settings.llm_model, max_tokens=256, n_samples=judge_samples, temperature=judge_temperature)
        if with_judge
        else None
    )
    fact_judge = (
        FactCoverageJudge(client, settings.llm_model, max_tokens=512, n_samples=judge_samples, temperature=judge_temperature)
        if with_fact_judge
        else None
    )
    unanswer_judge = (
        UnanswerableJudge(client, settings.llm_model, max_tokens=256, n_samples=judge_samples, temperature=judge_temperature)
        if with_unanswerable_judge
        else None
    )

    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    summary_file = Path(summary_path)
    summary_file.parent.mkdir(parents=True, exist_ok=True)

    overall = _SummaryAccumulator()
    by_type: Dict[str, _SummaryAccumulator] = {}
    by_answerable: Dict[str, _SummaryAccumulator] = {}

    need_generation = with_gen or with_judge or with_fact_judge or with_unanswerable_judge

    with out_file.open("w", encoding="utf-8") as handle:
        for sample in tqdm(dataset, desc="Evaluating"):
            question = str(sample.get("question", "")).strip()
            if not question:
                continue

            gold_doc_ids = sample.get("gold_doc_ids") or []
            gold_facts = sample.get("gold_facts") or []
            gold_answer = str(sample.get("gold_answer", "") or "")
            must_include = sample.get("must_include") or []
            must_not_include = sample.get("must_not_include") or []

            # Always retrieve (so retrieval metrics are comparable across modes)
            retrieval_results = service.retriever.retrieve(question, top_k=effective_k, filters=None)

            used_contexts = retrieval_results

            if mode == "oracle":
                evidence_spans = sample.get("evidence_spans") or []

                oracle_contexts = []

                # ===== 优先使用 evidence_spans =====
                if evidence_spans:
                    for span in evidence_spans:
                        oracle_contexts.append({
                            "doc_id": span.get("doc_id"),
                            "chunk_id": "oracle_evidence",
                            "score": 1.0,
                            "text": span.get("text"),
                            "source_path": span.get("doc_id"),
                            "line_start": None,
                            "line_end": None,
                        })
                else:
                # 如果没有 evidence_spans，fallback 到 gold_doc_ids
                    all_chunks = service.metadata.iter_all_chunks()
                    for chunk in all_chunks:
                        if chunk["doc_id"] in gold_doc_ids:
                            chunk_ref = f"{chunk['doc_id']}#{chunk['chunk_id']}"
                            oracle_contexts.append({
                                "doc_id": chunk["doc_id"],
                                "chunk_id": chunk_ref,
                                "score": 1.0,
                                "text": chunk["text"],
                                "source_path": chunk["source_path"],
                                "line_start": chunk.get("line_start"),
                                "line_end": chunk.get("line_end"),
                            })

                # ===== Token Budget 限制 =====
                MAX_TOKENS = 12000
                total_estimated_tokens = 0
                limited_contexts = []

                for ctx in oracle_contexts:
                    text = ctx["text"]
                    estimated_tokens = len(text) / 4
                    if total_estimated_tokens + estimated_tokens > MAX_TOKENS:
                        break
                    limited_contexts.append(ctx)
                    total_estimated_tokens += estimated_tokens

                used_contexts = limited_contexts

            retrieved = _build_retrieved(retrieval_results)
            retrieved_doc_ids = [item.get("doc_id") for item in retrieved if item.get("doc_id")]
            retrieval_evaluable = bool(gold_doc_ids)

            type_value = sample.get("type") or "unknown"
            answerability_value = sample.get("answerability", "answerable")

            record: Dict[str, object] = {
                "id": sample.get("id"),
                "question": question,
                "type": type_value,
                "tag": sample.get("tag"),
                "answerability": answerability_value,
                "mode": mode,

                "gold_doc_ids": gold_doc_ids,
                "gold_facts": gold_facts,
                "must_include": must_include,
                "must_not_include": must_not_include,
                "evidence_spans": sample.get("evidence_spans", []),

                "retrieved": retrieved,
                "hit@1": hit_at_k(retrieved_doc_ids, gold_doc_ids, 1),
                "hit@3": hit_at_k(retrieved_doc_ids, gold_doc_ids, 3),
                "hit@5": hit_at_k(retrieved_doc_ids, gold_doc_ids, 5),
                "recall@k": recall_at_k(retrieved_doc_ids, gold_doc_ids, effective_k),
                "mrr@k": mrr_at_k(retrieved_doc_ids, gold_doc_ids, effective_k),
                "retrieval_evaluable": retrieval_evaluable,
            }

            answer_text = ""
            if need_generation:
                if mode == "no_rag":
                    answer_text = _llm_only_answer(
                        client=client,
                        model=settings.llm_model,
                        question=question,
                        max_tokens=settings.llm_max_tokens,
                        temperature=settings.llm_temperature,
                    )
                    record["answer"] = answer_text
                    record["used_context"] = None
                    record["citations"] = []
                else:
                    payload = service.answerer.answer(query=question, top_k=effective_k, retrieval_results=used_contexts)
                    answer_text = str(payload.get("answer", "") or "")
                    record["answer"] = answer_text
                    record["used_context"] = payload.get("used_context")
                    record["citations"] = payload.get("citations", [])

            if need_generation:
                if gold_facts:
                    fact_hits = [fact for fact in gold_facts if contains_phrase(answer_text, fact)]
                    record["fact_coverage"] = len(fact_hits) / len(gold_facts) if gold_facts else 0.0
                    record["missing_facts"] = [fact for fact in gold_facts if fact not in fact_hits]

                if must_include:
                    include_hits = [item for item in must_include if contains_phrase(answer_text, item)]
                    missing_includes = [item for item in must_include if item not in include_hits]
                    record["must_include_rate"] = len(include_hits) / len(must_include) if must_include else 0.0
                    record["must_include_all"] = 1.0 if not missing_includes else 0.0
                    record["must_include_missing"] = missing_includes

                if must_not_include:
                    violations = [item for item in must_not_include if contains_phrase(answer_text, item)]
                    record["must_not_include_ok"] = 0.0 if violations else 1.0
                    record["must_not_include_violations"] = violations

                gold_text = ""
                if gold_facts:
                    gold_text = " ".join(gold_facts)
                elif gold_answer:
                    gold_text = gold_answer
                if gold_text:
                    record["em"] = exact_match(answer_text, gold_text)
                    record["f1"] = token_f1(answer_text, gold_text)

            if faith_judge is not None:
                record["faithfulness"] = faith_judge.judge(
                    question=question,
                    answer=answer_text,
                    contexts=(used_contexts if mode != "no_rag" else []),
                )

            if fact_judge is not None and gold_facts:
                record["fact_judge"] = fact_judge.judge(
                    question=question,
                    answer=answer_text,
                    contexts=(used_contexts if mode != "no_rag" else []),
                    gold_facts=[str(f) for f in gold_facts],
                )

            if unanswer_judge is not None and str(answerability_value).lower() == "unanswerable":
                record["unanswerable_judge"] = unanswer_judge.judge(
                    question=question,
                    answer=answer_text,
                    contexts=(used_contexts if mode != "no_rag" else []),
                )

            overall.update(record)
            by_type.setdefault(type_value, _SummaryAccumulator()).update(record)
            by_answerable.setdefault(answerability_value, _SummaryAccumulator()).update(record)

            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    summary: Dict[str, object] = {
        "mode": mode,
        "k": effective_k,
        "requested_k": k,
        "judge_samples": judge_samples,
        "judge_temperature": judge_temperature,
        "all": overall.as_dict(),
        "by_type": {key: agg.as_dict() for key, agg in by_type.items()} if by_type else {},
        "by_answerable": {key: agg.as_dict() for key, agg in by_answerable.items()} if by_answerable else {},
    }

    with summary_file.open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2)


def main(argv: Optional[Iterable[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="RAG evaluation runner")
    parser.add_argument("--dataset", required=True, help="Path to JSONL dataset")
    parser.add_argument("--k", type=int, default=10, help="Top-k retrieval size")
    parser.add_argument("--out", default="results.jsonl", help="Output JSONL path")
    parser.add_argument("--summary", default="summary.json", help="Summary JSON path")

    parser.add_argument(
        "--mode",
        choices=["rag", "no_rag", "oracle"],
        default="rag",
        help="rag: normal RAG. no_rag: LLM-only baseline. oracle: restrict contexts to gold_doc_ids when available.",
    )

    parser.add_argument("--with_gen", type=_parse_bool, default=True)
    parser.add_argument("--with_judge", type=_parse_bool, default=True)
    parser.add_argument("--with_fact_judge", type=_parse_bool, default=True)
    parser.add_argument("--with_unanswerable_judge", type=_parse_bool, default=True)
    parser.add_argument("--judge_samples", type=int, default=3)
    parser.add_argument("--judge_temperature", type=float, default=0.2)

    args = parser.parse_args(argv)

    run_eval(
        dataset_path=args.dataset,
        k=args.k,
        out_path=args.out,
        summary_path=args.summary,
        mode=args.mode,
        with_gen=args.with_gen,
        with_judge=args.with_judge,
        with_fact_judge=args.with_fact_judge,
        with_unanswerable_judge=args.with_unanswerable_judge,
        judge_samples=args.judge_samples,
        judge_temperature=args.judge_temperature,
    )


if __name__ == "__main__":
    main()
