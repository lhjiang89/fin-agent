"""Application-facing retrieval tool over the Day 22 public filing snapshot."""

from __future__ import annotations

from typing import Any

from fin_agent.hybrid_retrieval import (
    DEFAULT_RERANKER,
    reciprocal_rank_fusion,
    rerank_fused_candidates,
)
from fin_agent.keyword_retrieval import (
    load_chunks,
    load_manifest_documents,
    search_filings_keyword,
)
from fin_agent.vector_retrieval import search_filings_vector


SUPPORTED_SYMBOLS = ("HK.00700", "HK.01698")
RETRIEVAL_MODES = ("keyword", "vector", "hybrid", "hybrid_rerank")
TOP_K = 5


def _public_result(
    row: dict[str, Any],
    rank: int,
    mode: str,
    chunk: dict[str, Any],
    documents: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    result = {
        "rank": rank,
        "chunk_id": row["chunk_id"],
        "document_id": row["document_id"],
        "symbol": row["symbol"],
        "page": row["page"],
        "anchor": row["anchor"],
        "citation": f"{row['document_id']} p.{row['page']} ({row['anchor']})",
        "text_preview": row["text_preview"],
        "evidence_text": chunk["text"],
        "section_headings": chunk.get("section_headings", []),
        "period": chunk.get("period", {}),
        "document_title": documents.get(row["document_id"], {}).get("title_en")
        or documents.get(row["document_id"], {}).get("title_zh"),
        "reporting_period": documents.get(row["document_id"], {}).get("reporting_period"),
    }
    for key in (
        "score",
        "matched_terms",
        "rank_reason",
        "rrf_score",
        "rank_by_source",
        "contribution_by_source",
        "pre_rerank_rank",
        "rerank_score",
        "post_rerank_rank",
    ):
        if key in row:
            result[key] = row[key]
    result["retrieval_mode"] = mode
    return result


def search_filings(
    query: str,
    symbol: str,
    as_of: str,
    *,
    mode: str = "hybrid_rerank",
    top_k: int = TOP_K,
) -> dict[str, Any]:
    """Search archived filing chunks; mode and cutoff are application-controlled."""
    if symbol not in SUPPORTED_SYMBOLS:
        raise ValueError(f"unsupported symbol: {symbol}")
    if mode not in RETRIEVAL_MODES:
        raise ValueError(f"unsupported retrieval mode: {mode}")
    if not 1 <= top_k <= 20:
        raise ValueError("top_k must be between 1 and 20")

    chunks_by_id = {row["chunk_id"]: row for row in load_chunks()}
    documents = load_manifest_documents()

    common = {
        "as_of": as_of,
        "symbol": symbol,
        "allowed_symbols": SUPPORTED_SYMBOLS,
        "top_k": TOP_K if mode in ("hybrid", "hybrid_rerank") else top_k,
    }
    if mode == "keyword":
        result = search_filings_keyword(query, **common)
        rows = result["results"][:top_k]
        public_rows = [
            _public_result(row, rank, mode, chunks_by_id[row["chunk_id"]], documents)
            for rank, row in enumerate(rows, 1)
        ]
        return {
            "retrieval": "filing_search.v1",
            "mode": mode,
            "query": query,
            "symbol": symbol,
            "as_of": as_of,
            "candidate_chunks": result["candidate_chunks"],
            "top_k": top_k,
            "results": public_rows,
        }
    if mode == "vector":
        result = search_filings_vector(query, **common)
        rows = result["results"][:top_k]
        public_rows = [
            _public_result(row, rank, mode, chunks_by_id[row["chunk_id"]], documents)
            for rank, row in enumerate(rows, 1)
        ]
        return {
            "retrieval": "filing_search.v1",
            "mode": mode,
            "query": query,
            "symbol": symbol,
            "as_of": as_of,
            "candidate_chunks": result["candidate_chunks"],
            "top_k": top_k,
            "results": public_rows,
        }

    keyword_result = search_filings_keyword(query, **common)
    vector_result = search_filings_vector(query, **common)
    keyword_rows = keyword_result["results"]
    vector_rows = vector_result["results"]
    fused = reciprocal_rank_fusion({"keyword": keyword_rows, "vector": vector_rows})
    if mode == "hybrid_rerank":
        ranked = rerank_fused_candidates(
            query, fused, chunks_by_id, documents=documents, model_name=DEFAULT_RERANKER
        )
    else:
        ranked = []
        for row in fused:
            chunk = chunks_by_id[row["chunk_id"]]
            source = chunk["source"]
            row = dict(row)
            row.update(
                {
                    "document_id": chunk["document_id"],
                    "symbol": chunk["issuer"]["symbol"],
                    "page": source["page"],
                    "anchor": source["anchor"],
                    "text_preview": chunk["text"][:220].replace("\n", " / "),
                }
            )
            ranked.append(row)

    keyword_rank = {row["chunk_id"]: row["rank"] for row in keyword_rows}
    vector_rank = {row["chunk_id"]: row["rank"] for row in vector_rows}
    public_rows = []
    for index, row in enumerate(ranked[:top_k], 1):
        public_row = _public_result(
            row, index, mode, chunks_by_id[row["chunk_id"]], documents
        )
        public_row["keyword_rank"] = keyword_rank.get(row["chunk_id"])
        public_row["vector_rank"] = vector_rank.get(row["chunk_id"])
        public_rows.append(public_row)
    return {
        "retrieval": "filing_search.v1",
        "mode": mode,
        "query": query,
        "symbol": symbol,
        "as_of": as_of,
        "candidate_chunks": keyword_result["candidate_chunks"],
        "candidate_union_count": len(fused),
        "top_k": top_k,
        "results": public_rows,
    }
