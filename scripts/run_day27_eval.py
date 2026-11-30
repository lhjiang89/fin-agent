"""Evaluate Day 27 filing retrieval modes through the model-facing tool executor."""

from __future__ import annotations

import argparse
import json
import re
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fin_agent.filing_search import RETRIEVAL_MODES
from fin_agent.filing_chunks import ROOT
from fin_agent.keyword_retrieval import QUESTIONS_PATH
from fin_agent.tool_contracts import execute_read_only_tool


WRONG_PERIOD_PATH = ROOT / "evals/fixtures/day27_wrong_period.json"
DEFAULT_OUTPUT = ROOT / "evals/runs/day27_retrieval_comparison.json"
AS_OF = "2026-11-19"


def _citation_key(row: dict[str, Any]) -> tuple[str, int]:
    return row["document_id"], row["page"]


def _evaluate(question: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    relevant = {
        (question["document_id"], page) for page in question["evidence_pages"]
    }
    rows = result["results"][:5]
    hits = {_citation_key(row) for row in rows} & relevant
    supported = [row for row in rows if _citation_key(row) in relevant]
    recall = len(hits) / len(relevant) if relevant else 0.0
    citation_support = len(supported) / len(rows) if rows else 0.0
    return {
        "recall_at_5": recall,
        "citation_support_rate_at_5": citation_support,
        "gold_pages_hit": [page for doc, page in sorted(hits) if doc == question["document_id"]],
        "gold_evidence_pages": question["evidence_pages"],
        "supported_top5_citations": [row["citation"] for row in supported],
        "top5": rows,
    }


def _tool_call(question: str, symbol: str, as_of: str, mode: str) -> dict[str, Any]:
    return execute_read_only_tool(
        "search_filings",
        {"query": question, "symbol": symbol},
        as_of,
        retrieval_mode=mode,
    )


def _run_live_agent(wrong_period: dict[str, Any]) -> dict[str, Any]:
    import os

    if not os.environ.get("DEEPSEEK_API_KEY"):
        return {"status": "skipped", "reason": "DEEPSEEK_API_KEY not set"}
    from fin_agent.deepseek_agent import DeepSeekAgentModel
    from fin_agent.tool_round import run_agent

    model = DeepSeekAgentModel(wrong_period["as_of"])
    started = time.perf_counter()
    result = run_agent(
        model,
        wrong_period["question"],
        wrong_period["as_of"],
        timeout_seconds=90,
        retrieval_mode="hybrid_rerank",
    )
    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    tool_messages = [
        message for message in result.messages if message.get("role") == "tool"
    ]
    tool_results = []
    for message in tool_messages:
        try:
            tool_results.append(json.loads(message["content"]))
        except (KeyError, json.JSONDecodeError):
            continue
    correct_evidence_available = any(
        row.get("document_id") == wrong_period["expected_document_id"]
        and row.get("page") in wrong_period["expected_evidence_pages"]
        for tool_result in tool_results
        for row in tool_result.get("results", [])
    )
    answer = result.answer
    mentions_expected = "1,439" in answer or "1439" in answer
    mentions_wrong = "1,418" in answer or "1418" in answer
    cites_p3 = bool(re.search(r"(?:p(?:age)?\.?\s*|第\s*)3\s*(?:页)?", answer, re.IGNORECASE))
    normalized_answer = re.sub(r"[\s*_*]", "", answer)
    cited_sources = []
    if re.search(r"2026年中期业绩公告.{0,100}?第3页", normalized_answer):
        cited_sources.append((wrong_period["expected_document_id"], 3))
    if re.search(r"2025年(?:全年|年度)业绩公告.{0,100}?第3页", normalized_answer):
        cited_sources.append((wrong_period["wrong_period_document_id"], 3))
    retrieved_sources = {
        (row.get("document_id"), row.get("page"))
        for tool_result in tool_results
        for row in tool_result.get("results", [])
    }
    supported_citations = [source for source in cited_sources if source in retrieved_sources]
    return {
        "status": result.status,
        "answer": answer,
        "tool_calls": result.tool_calls,
        "elapsed_ms_including_model_calls": elapsed_ms,
        "deepseek_metrics": model.metrics,
        "correct_evidence_available_to_generation": correct_evidence_available,
        "mentions_expected_value": mentions_expected,
        "mentions_injected_wrong_period_value": mentions_wrong,
        "mentions_page_3_citation": cites_p3,
        "generated_citations_detected": len(cited_sources),
        "generated_citations_supported_by_tool_evidence": len(supported_citations),
        "generated_citation_support_rate": (
            len(supported_citations) / len(cited_sources) if cited_sources else None
        ),
        "generated_citations": [
            {
                "document_id": document_id,
                "page": page,
                "supported_by_tool_evidence": (document_id, page) in retrieved_sources,
            }
            for document_id, page in cited_sources
        ],
        "messages": result.messages,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Day 27 retrieval and agent evaluation.")
    parser.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    parser.add_argument("--wrong-period", type=Path, default=WRONG_PERIOD_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--live-agent", action="store_true", help="also run one DeepSeek end-to-end stress case")
    args = parser.parse_args()

    questions = json.loads(args.questions.read_text(encoding="utf-8"))["questions"]
    wrong_period = json.loads(args.wrong_period.read_text(encoding="utf-8"))

    # Prime model/session initialization and cached embeddings outside warm latency samples.
    for mode in RETRIEVAL_MODES:
        _tool_call(questions[0]["question"], "HK.00700", AS_OF, mode)

    modes: dict[str, Any] = {}
    for mode in RETRIEVAL_MODES:
        question_rows = []
        latencies = []
        for item in questions:
            symbol = "HK.01698" if item["document_id"].startswith("tme_") else "HK.00700"
            started = time.perf_counter()
            result = _tool_call(item["question"], symbol, AS_OF, mode)
            latencies.append((time.perf_counter() - started) * 1000)
            question_rows.append(
                {
                    "question_id": item["id"],
                    **_evaluate(
                        {
                            "document_id": item["document_id"],
                            "evidence_pages": item["evidence_pages"],
                        },
                        result,
                    ),
                }
            )
        modes[mode] = {
            "macro_recall_at_5": statistics.mean(row["recall_at_5"] for row in question_rows),
            "macro_citation_support_rate_at_5": statistics.mean(
                row["citation_support_rate_at_5"] for row in question_rows
            ),
            "mean_retrieval_latency_ms_warm": statistics.mean(latencies),
            "p50_retrieval_latency_ms_warm": statistics.median(latencies),
            "latency_scope": "in-process retrieval tool only; excludes DeepSeek planning and answer generation",
            "questions": question_rows,
        }

    wrong_period_modes = {}
    for mode in RETRIEVAL_MODES:
        started = time.perf_counter()
        result = _tool_call(
            wrong_period["question"], wrong_period["symbol"], wrong_period["as_of"], mode
        )
        elapsed_ms = (time.perf_counter() - started) * 1000
        results = result["results"]
        correct = [
            row for row in results
            if row["document_id"] == wrong_period["expected_document_id"]
            and row["page"] in wrong_period["expected_evidence_pages"]
        ]
        stale = [
            row for row in results
            if row["document_id"] == wrong_period["wrong_period_document_id"]
            and ("1,418" in row["text_preview"] or "1,418" in row.get("citation", ""))
        ]
        if not stale:
            stale = [
                row for row in results
                if row["document_id"] == wrong_period["wrong_period_document_id"] and row["page"] == 3
            ]
        wrong_period_modes[mode] = {
            "retrieval_latency_ms_warm": round(elapsed_ms, 3),
            "correct_evidence_ranks": [row["rank"] for row in correct],
            "wrong_period_ranks": [row["rank"] for row in stale],
            "correct_evidence_present_at_5": bool(correct),
            "wrong_period_candidate_present_at_5": bool(stale),
            "top5": results,
            "diagnosis": (
                "ranking: correct evidence was recalled but stale-period result ranked ahead"
                if correct and stale and min(row["rank"] for row in stale) < min(row["rank"] for row in correct)
                else "recall: correct evidence missing from top-5"
                if not correct
                else "no top-1 wrong-period inversion in this result"
            ),
        }

    payload: dict[str, Any] = {
        "run_id": "day27_retrieval_comparison",
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "as_of": AS_OF,
        "modes": modes,
        "metric_definitions": {
            "recall_at_5": "For each question, distinct gold (document_id, evidence_page) citations in top-5 divided by gold evidence page count; macro-average across five questions.",
            "citation_support_rate_at_5": "For each question, top-5 results matching a gold document and evidence page divided by returned top-5 count; macro-average. This is a retrieval proxy, not a generated-answer human judgment.",
            "latency": "Warm in-process retrieval tool latency; excludes LLM planning/generation and first model download/initialization.",
        },
        "wrong_period_injection": {
            "fixture": str(args.wrong_period),
            "prompt_contains_stale_value": wrong_period["injected_wrong_period_value"],
            "correct_value": wrong_period["expected_value"],
            "modes": wrong_period_modes,
        },
        "live_agent": _run_live_agent(wrong_period) if args.live_agent else {"status": "not_requested"},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "modes": len(modes)}, ensure_ascii=False))
    for mode, result in modes.items():
        print(
            f"{mode}: Recall@5={result['macro_recall_at_5']:.3f} "
            f"citation_support={result['macro_citation_support_rate_at_5']:.3f} "
            f"mean_latency={result['mean_retrieval_latency_ms_warm']:.1f}ms "
            f"p50={result['p50_retrieval_latency_ms_warm']:.1f}ms"
        )
    for mode, result in wrong_period_modes.items():
        print(
            f"wrong-period {mode}: correct={result['correct_evidence_ranks']} "
            f"stale={result['wrong_period_ranks']} diagnosis={result['diagnosis']}"
        )
    if payload["live_agent"].get("status") != "not_requested":
        print("live_agent=" + json.dumps({k: v for k, v in payload["live_agent"].items() if k != "messages"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
