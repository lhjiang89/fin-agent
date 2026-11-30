"""Day 25 multilingual dense-vector retrieval over filing chunks.

The first-stage permission, symbol, document, and as-of filters are shared with
the Day 24 keyword baseline. Embeddings are cached locally by chunk text hash;
cosine similarity is calculated exactly over the filtered candidates.
"""

from __future__ import annotations

import hashlib
import json
import math
from functools import lru_cache
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from fin_agent.filing_chunks import DEFAULT_MANIFEST, ROOT
from fin_agent.keyword_retrieval import (
    CHUNKS_PATH,
    SearchFilters,
    filter_chunks,
    load_chunks,
    load_manifest_documents,
    searchable_text,
)


RETRIEVAL = "vector_retrieval.v1"
DEFAULT_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
DEFAULT_CACHE = ROOT / ".cache/day25_vector_embeddings.json"


@dataclass
class VectorRankedChunk:
    chunk_id: str
    score: float
    page: int
    anchor: str
    document_id: str
    symbol: str
    kind: str
    chunk: dict[str, Any] = field(repr=False)


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize(vector: Sequence[float]) -> tuple[float, ...]:
    norm = math.sqrt(sum(float(value) * float(value) for value in vector))
    if norm == 0:
        return tuple(0.0 for _ in vector)
    return tuple(float(value) / norm for value in vector)


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right):
        raise ValueError("embedding dimensions must match")
    left_norm = normalize(left)
    right_norm = normalize(right)
    return sum(a * b for a, b in zip(left_norm, right_norm))


class EmbeddingCache:
    """Small local JSON cache; entries are valid only for the selected model and text."""

    def __init__(self, path: Path, model_name: str):
        self.path = path
        self.model_name = model_name
        self.vectors: dict[str, dict[str, Any]] = {}
        if path.exists():
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("model") == model_name:
                self.vectors = payload.get("vectors", {})

    def get(self, chunk_id: str, text: str) -> tuple[float, ...] | None:
        row = self.vectors.get(chunk_id)
        if row and row.get("text_sha256") == _text_hash(text):
            return tuple(row["vector"])
        return None

    def put(self, chunk_id: str, text: str, vector: Sequence[float]) -> None:
        self.vectors[chunk_id] = {
            "text_sha256": _text_hash(text),
            "vector": [float(value) for value in vector],
        }

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"model": self.model_name, "vectors": self.vectors}
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.path)


@lru_cache(maxsize=2)
def _load_model(model_name: str):
    try:
        from fastembed import TextEmbedding
    except ImportError as exc:  # pragma: no cover - exercised by CLI error path
        raise RuntimeError("Install vector retrieval dependency with `pip install -r requirements.txt`.") from exc
    return TextEmbedding(model_name=model_name)


def _embed(model: Any, texts: list[str]) -> list[tuple[float, ...]]:
    # FastEmbed yields normalized 384-dimensional vectors for the selected model.
    # Normalize again so this module's cosine calculation does not rely on that detail.
    return [normalize(vector.tolist()) for vector in model.embed(texts)]


def _rank(
    question_vector: Sequence[float],
    candidates: list[dict[str, Any]],
    candidate_vectors: dict[str, tuple[float, ...]],
    *,
    top_k: int,
) -> list[VectorRankedChunk]:
    ranked: list[VectorRankedChunk] = []
    for chunk in candidates:
        source = chunk["source"]
        ranked.append(
            VectorRankedChunk(
                chunk_id=chunk["chunk_id"],
                score=cosine_similarity(question_vector, candidate_vectors[chunk["chunk_id"]]),
                page=source["page"],
                anchor=source["anchor"],
                document_id=chunk["document_id"],
                symbol=chunk["issuer"]["symbol"],
                kind=chunk["kind"],
                chunk=chunk,
            )
        )
    ranked.sort(key=lambda row: (-row.score, row.chunk_id))
    return ranked[:top_k]


def search_filings_vector(
    question: str,
    *,
    as_of: str,
    symbol: str | None = None,
    allowed_symbols: Iterable[str] | None = None,
    document_id: str | None = None,
    top_k: int = 5,
    chunks_path: Path = CHUNKS_PATH,
    manifest_path: Path = DEFAULT_MANIFEST,
    cache_path: Path = DEFAULT_CACHE,
    model_name: str = DEFAULT_MODEL,
) -> dict[str, Any]:
    chunks = load_chunks(chunks_path)
    documents = load_manifest_documents(manifest_path)
    filters = SearchFilters(
        as_of=as_of,
        symbol=symbol,
        allowed_symbols=frozenset(allowed_symbols) if allowed_symbols is not None else None,
        document_id=document_id,
    )
    # Apply access and temporal filters before any embedding or similarity work.
    candidates, filter_stats = filter_chunks(chunks, documents, filters)
    cache = EmbeddingCache(cache_path, model_name)
    candidate_texts = {
        chunk["chunk_id"]: searchable_text(chunk, documents) for chunk in candidates
    }
    missing = [chunk for chunk in candidates if cache.get(chunk["chunk_id"], candidate_texts[chunk["chunk_id"]]) is None]
    model = _load_model(model_name) if missing else None
    for offset in range(0, len(missing), 64):
        batch = missing[offset:offset + 64]
        vectors = _embed(model, [candidate_texts[row["chunk_id"]] for row in batch])
        for chunk, vector in zip(batch, vectors):
            cache.put(chunk["chunk_id"], candidate_texts[chunk["chunk_id"]], vector)
    if missing:
        cache.save()

    vector_by_id = {
        chunk["chunk_id"]: cache.get(chunk["chunk_id"], candidate_texts[chunk["chunk_id"]])
        for chunk in candidates
    }
    query_model = model or _load_model(model_name)
    question_vector = _embed(query_model, [question])[0]
    ranked = _rank(question_vector, candidates, vector_by_id, top_k=top_k)
    return {
        "retrieval": RETRIEVAL,
        "model": model_name,
        "similarity": "cosine_similarity_exact",
        "question": question,
        "filters": filters.describe(),
        "filter_stats": filter_stats,
        "candidate_chunks": len(candidates),
        "top_k": top_k,
        "embedding_cache": {"path": str(cache_path), "new_vectors": len(missing)},
        "results": [
            {
                "rank": index + 1,
                "chunk_id": row.chunk_id,
                "score": round(row.score, 6),
                "page": row.page,
                "anchor": row.anchor,
                "document_id": row.document_id,
                "symbol": row.symbol,
                "kind": row.kind,
                "text_preview": row.chunk["text"][:220].replace("\n", " / "),
            }
            for index, row in enumerate(ranked)
        ],
    }
