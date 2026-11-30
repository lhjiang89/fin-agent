"""Day 26: reciprocal-rank fusion and cross-encoder reranking."""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Iterable

from fin_agent.keyword_retrieval import load_manifest_documents, searchable_text


RRF_K = 60
DEFAULT_RERANKER = "fin-agent/bge-reranker-v2-m3-int8"
RERANKER_SOURCE = "onnx-community/bge-reranker-v2-m3-ONNX"


def reciprocal_rank_fusion(
    rankings: dict[str, Iterable[dict[str, Any]]], *, k: int = RRF_K
) -> list[dict[str, Any]]:
    """Fuse ranked result lists using RRF; input ranks are one-based."""
    if k <= 0:
        raise ValueError("RRF k must be positive")
    fused: dict[str, dict[str, Any]] = {}
    for source, rows in rankings.items():
        seen: set[str] = set()
        for row in rows:
            chunk_id = row["chunk_id"]
            if chunk_id in seen:
                continue
            seen.add(chunk_id)
            rank = int(row["rank"])
            if rank < 1:
                raise ValueError("input ranks must be one-based positive integers")
            entry = fused.setdefault(
                chunk_id,
                {
                    "chunk_id": chunk_id,
                    "rrf_score": 0.0,
                    "rank_by_source": {},
                    "contribution_by_source": {},
                },
            )
            contribution = 1.0 / (k + rank)
            entry["rrf_score"] += contribution
            entry["rank_by_source"][source] = rank
            entry["contribution_by_source"][source] = contribution
    rows = list(fused.values())
    rows.sort(key=lambda row: (-row["rrf_score"], row["chunk_id"]))
    for rank, row in enumerate(rows, start=1):
        row["pre_rerank_rank"] = rank
        row["rrf_score"] = round(row["rrf_score"], 10)
        row["contribution_by_source"] = {
            source: round(score, 10) for source, score in row["contribution_by_source"].items()
        }
    return rows


def manual_rrf_score(ranks: Iterable[int], *, k: int = RRF_K) -> float:
    """Small helper also used by the CLI's explicit hand-calculation check."""
    if k <= 0:
        raise ValueError("RRF k must be positive")
    values = list(ranks)
    if any(rank < 1 for rank in values):
        raise ValueError("input ranks must be one-based positive integers")
    return sum(1.0 / (k + rank) for rank in values)


def _register_custom_bge_reranker() -> None:
    from fastembed.common.model_description import ModelSource
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    if any(row["model"] == DEFAULT_RERANKER for row in TextCrossEncoder.list_supported_models()):
        return
    TextCrossEncoder.add_custom_model(
        model=DEFAULT_RERANKER,
        sources=ModelSource(hf=RERANKER_SOURCE),
        model_file="onnx/model_int8.onnx",
        description="Quantized multilingual BGE reranker v2 M3",
        license="apache-2.0",
        size_in_gb=0.57,
    )


@lru_cache(maxsize=2)
def load_reranker(model_name: str = DEFAULT_RERANKER):
    try:
        from fastembed.rerank.cross_encoder import TextCrossEncoder
    except ImportError as exc:  # pragma: no cover - CLI error path
        raise RuntimeError("Install FastEmbed with `pip install -r requirements.txt`.") from exc
    if model_name == DEFAULT_RERANKER:
        _register_custom_bge_reranker()
    return TextCrossEncoder(model_name=model_name)


def rerank_fused_candidates(
    question: str,
    candidates: list[dict[str, Any]],
    chunks_by_id: dict[str, dict[str, Any]],
    *,
    documents: dict[str, dict[str, Any]] | None = None,
    model_name: str = DEFAULT_RERANKER,
) -> list[dict[str, Any]]:
    """Rerank the fused candidate union with a multilingual cross encoder."""
    if not candidates:
        return []
    documents = documents or load_manifest_documents()
    model = load_reranker(model_name)
    passages = [searchable_text(chunks_by_id[row["chunk_id"]], documents) for row in candidates]
    scores = list(model.rerank(question, passages, batch_size=8))
    if len(scores) != len(candidates):
        raise RuntimeError("reranker returned a different number of scores than input candidates")
    reranked = []
    for fused, score in zip(candidates, scores):
        row = dict(fused)
        row["rerank_score"] = float(score)
        reranked.append(row)
    reranked.sort(key=lambda row: (-row["rerank_score"], -row["rrf_score"], row["chunk_id"]))
    for rank, row in enumerate(reranked, start=1):
        row["post_rerank_rank"] = rank
        chunk = chunks_by_id[row["chunk_id"]]
        row["page"] = chunk["source"]["page"]
        row["anchor"] = chunk["source"]["anchor"]
        row["document_id"] = chunk["document_id"]
        row["symbol"] = chunk["issuer"]["symbol"]
        row["text_preview"] = chunk["text"][:220].replace("\n", " / ")
    return reranked
