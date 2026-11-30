"""Run Day 25 dense vector retrieval over the fixed Day 22 question set."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from fin_agent.keyword_retrieval import QUESTIONS_PATH, ROOT, infer_symbol, load_manifest_documents
from fin_agent.vector_retrieval import DEFAULT_CACHE, DEFAULT_MODEL, search_filings_vector


DEFAULT_AS_OF = "2026-11-19"
DEFAULT_ALLOWED = ("HK.00700", "HK.01698")
DEFAULT_OUTPUT = ROOT / "evals/runs/day25_vector_baseline.json"
KEYWORD_BASELINE = ROOT / "evals/runs/day24_keyword_baseline.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Day 25 multilingual vector retrieval.")
    parser.add_argument("--as-of", default=DEFAULT_AS_OF)
    parser.add_argument("--allowed-symbols", nargs="*", default=list(DEFAULT_ALLOWED))
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    parser.add_argument("--keyword-baseline", type=Path, default=KEYWORD_BASELINE)
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    args = parser.parse_args()

    questions = json.loads(args.questions.read_text(encoding="utf-8"))["questions"]
    documents = load_manifest_documents()
    keyword_payload = json.loads(args.keyword_baseline.read_text(encoding="utf-8"))
    keyword_by_id = {row["question_id"]: row for row in keyword_payload["questions"]}
    runs = []
    for item in questions:
        symbol = infer_symbol(item["question"], item.get("document_id"), documents)
        vector_result = search_filings_vector(
            item["question"],
            as_of=args.as_of,
            symbol=symbol,
            allowed_symbols=args.allowed_symbols,
            document_id=None,
            cache_path=args.cache,
            model_name=args.model,
        )
        keyword_result = keyword_by_id[item["id"]]
        gold_pages = set(item["evidence_pages"])
        gold_doc = item["document_id"]
        vector_hits = [row for row in vector_result["results"] if row["document_id"] == gold_doc and row["page"] in gold_pages]
        keyword_hits = [row for row in keyword_result["results"] if row["document_id"] == gold_doc and row["page"] in gold_pages]
        vector_result.update(
            {
                "question_id": item["id"],
                "gold_document_id": gold_doc,
                "gold_evidence_pages": item["evidence_pages"],
                "symbol_resolved": symbol,
                "comparison_to_keyword": {
                    "keyword_top5": [row["chunk_id"] for row in keyword_result["results"]],
                    "vector_top5": [row["chunk_id"] for row in vector_result["results"]],
                    "top5_overlap_count": len(
                        set(row["chunk_id"] for row in keyword_result["results"])
                        & set(row["chunk_id"] for row in vector_result["results"])
                    ),
                    "gold_page_hit_in_top5_keyword": bool(keyword_hits),
                    "gold_page_hit_in_top5_vector": bool(vector_hits),
                    "gold_page_ranks_keyword": [row["rank"] for row in keyword_hits],
                    "gold_page_ranks_vector": [row["rank"] for row in vector_hits],
                },
            }
        )
        runs.append(vector_result)

    payload = {
        "run_id": "day25_vector_baseline",
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "as_of": args.as_of,
        "allowed_symbols": args.allowed_symbols,
        "model": args.model,
        "model_dimension": 384,
        "model_max_tokens": 128,
        "notes": [
            "Same five frozen questions and symbol/as-of filters as Day 24.",
            "Cosine similarity is exhaustive over the filtered candidate set; no approximate index is used.",
            "Gold-page hit is a proxy measure based on the Day 22 document and evidence-page labels.",
        ],
        "questions": runs,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "question_count": len(runs)}, ensure_ascii=False))
    for run in runs:
        top = ", ".join(
            f"{row['rank']}:{row['chunk_id'].rsplit(':', 1)[-1]}@{row['score']:.4f}"
            for row in run["results"]
        )
        comparison = run["comparison_to_keyword"]
        print(
            f"{run['question_id']} candidates={run['candidate_chunks']} top5={top} "
            f"gold_page_hit keyword={comparison['gold_page_hit_in_top5_keyword']} "
            f"vector={comparison['gold_page_hit_in_top5_vector']}"
        )


if __name__ == "__main__":
    main()
