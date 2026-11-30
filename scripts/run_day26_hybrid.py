"""Fuse Day 24 keyword and Day 25 vector results, then cross-encoder rerank."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fin_agent.filing_chunks import ROOT
from fin_agent.hybrid_retrieval import (
    DEFAULT_RERANKER,
    RRF_K,
    manual_rrf_score,
    reciprocal_rank_fusion,
    rerank_fused_candidates,
)
from fin_agent.keyword_retrieval import (
    QUESTIONS_PATH,
    load_chunks,
    load_manifest_documents,
)


DEFAULT_KEYWORD = ROOT / "evals/runs/day24_keyword_baseline.json"
DEFAULT_VECTOR = ROOT / "evals/runs/day25_vector_baseline.json"
DEFAULT_OUTPUT = ROOT / "evals/runs/day26_hybrid_rerank.json"


def _gold_ranks(rows: list[dict[str, Any]], item: dict[str, Any]) -> list[int]:
    gold_doc = item["document_id"]
    gold_pages = set(item["evidence_pages"])
    return [
        row["post_rerank_rank"]
        for row in rows
        if row.get("document_id") == gold_doc and row.get("page") in gold_pages
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Day 26 RRF and cross-encoder reranking.")
    parser.add_argument("--keyword", type=Path, default=DEFAULT_KEYWORD)
    parser.add_argument("--vector", type=Path, default=DEFAULT_VECTOR)
    parser.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--reranker-model", default=DEFAULT_RERANKER)
    parser.add_argument("--rrf-k", type=int, default=RRF_K)
    args = parser.parse_args()

    keyword_payload = json.loads(args.keyword.read_text(encoding="utf-8"))
    vector_payload = json.loads(args.vector.read_text(encoding="utf-8"))
    questions = json.loads(args.questions.read_text(encoding="utf-8"))["questions"]
    chunks = load_chunks()
    chunks_by_id = {row["chunk_id"]: row for row in chunks}
    documents = load_manifest_documents()
    keyword_by_id = {row["question_id"]: row for row in keyword_payload["questions"]}
    vector_by_id = {row["question_id"]: row for row in vector_payload["questions"]}
    questions_by_id = {row["id"]: row for row in questions}

    # D22-Q2:p003:c001 occurs at rank 2 in each list: 1/(60+2) + 1/(60+2).
    handcheck_chunk = "tencent_hk00700_2025_annual_results:p003:c001"
    handcheck_keyword_rows = keyword_by_id["D22-Q2"]["results"]
    handcheck_vector_rows = vector_by_id["D22-Q2"]["results"]
    expected_keyword_rank = next(
        (row["rank"] for row in handcheck_keyword_rows if row["chunk_id"] == handcheck_chunk), None
    )
    expected_vector_rank = next(
        (row["rank"] for row in handcheck_vector_rows if row["chunk_id"] == handcheck_chunk), None
    )
    if (expected_keyword_rank, expected_vector_rank) != (2, 2):
        raise AssertionError("D22-Q2 manual-check chunk must occur at rank 2 in both source lists")
    handcheck = manual_rrf_score([expected_keyword_rank, expected_vector_rank], k=args.rrf_k)
    if args.rrf_k == 60 and abs(handcheck - (1 / 62 + 1 / 62)) > 1e-12:
        raise AssertionError("RRF manual calculation did not match the implementation")

    runs = []
    for question_id, question_item in questions_by_id.items():
        keyword_rows = keyword_by_id[question_id]["results"]
        vector_rows = vector_by_id[question_id]["results"]
        fused = reciprocal_rank_fusion(
            {"keyword": keyword_rows, "vector": vector_rows}, k=args.rrf_k
        )
        if question_id == "D22-Q2":
            fused_check = next(row for row in fused if row["chunk_id"] == handcheck_chunk)
            if abs(fused_check["rrf_score"] - handcheck) > 1e-9:
                raise AssertionError("RRF fusion score does not match the manual hand calculation")
        reranked = rerank_fused_candidates(
            question_item["question"],
            fused,
            chunks_by_id,
            documents=documents,
            model_name=args.reranker_model,
        )
        keyword_gold_ranks = [
            row["rank"]
            for row in keyword_rows
            if row["document_id"] == question_item["document_id"]
            and row["page"] in question_item["evidence_pages"]
        ]
        vector_gold_ranks = [
            row["rank"]
            for row in vector_rows
            if row["document_id"] == question_item["document_id"]
            and row["page"] in question_item["evidence_pages"]
        ]
        for row in reranked:
            row["in_top5_keyword"] = row["chunk_id"] in {
                item["chunk_id"] for item in keyword_rows
            }
            row["in_top5_vector"] = row["chunk_id"] in {
                item["chunk_id"] for item in vector_rows
            }
        runs.append(
            {
                "question_id": question_id,
                "question": question_item["question"],
                "gold_document_id": question_item["document_id"],
                "gold_evidence_pages": question_item["evidence_pages"],
                "candidate_union_count": len(reranked),
                "gold_page_ranks": {
                    "keyword_top5": keyword_gold_ranks,
                    "vector_top5": vector_gold_ranks,
                    "rrf_before_rerank": [
                        row["pre_rerank_rank"]
                        for row in fused
                        if chunks_by_id[row["chunk_id"]]["document_id"] == question_item["document_id"]
                        and chunks_by_id[row["chunk_id"]]["source"]["page"] in question_item["evidence_pages"]
                    ],
                    "cross_encoder_after_rerank": _gold_ranks(reranked, question_item),
                },
                "fusion_candidates": reranked,
                "final_top5": reranked[:5],
            }
        )

    payload = {
        "run_id": "day26_hybrid_rerank",
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "as_of": keyword_payload["as_of"],
        "allowed_symbols": keyword_payload["allowed_symbols"],
        "rrf_k": args.rrf_k,
        "reranker_model": args.reranker_model,
        "reranker_model_source": "onnx-community/bge-reranker-v2-m3-ONNX (INT8)",
        "reranker_score_scale": "raw cross-encoder scores; not probabilities",
        "reranker_type": "multilingual_cross_encoder",
        "source_top_k": 5,
        "hand_calculation_check": {
            "question_id": "D22-Q2",
            "chunk_id": handcheck_chunk,
            "keyword_rank": expected_keyword_rank,
            "vector_rank": expected_vector_rank,
            "calculation": f"1/({args.rrf_k}+{expected_keyword_rank}) + 1/({args.rrf_k}+{expected_vector_rank})",
            "score": handcheck,
        },
        "notes": [
            "RRF is calculated over the union of each baseline's top five; candidates outside both top-five lists cannot be recovered here.",
            "Reranking uses cross-encoder relevance scores over the original chunk searchable text, while preserving RRF scores and ranks.",
            "Gold-page ranks are a fixed-label proxy, not complete human relevance judgments.",
        ],
        "questions": runs,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "question_count": len(runs)}, ensure_ascii=False))
    for run in runs:
        top = ", ".join(
            f"{row['post_rerank_rank']}:{row['chunk_id'].rsplit(':', 1)[-1]}"
            f"(RRF#{row['pre_rerank_rank']}, {row['rerank_score']:.3f})"
            for row in run["final_top5"]
        )
        ranks = run["gold_page_ranks"]
        print(
            f"{run['question_id']} union={run['candidate_union_count']} top5={top} "
            f"gold ranks RRF={ranks['rrf_before_rerank']} "
            f"rerank={ranks['cross_encoder_after_rerank']}"
        )


if __name__ == "__main__":
    main()
