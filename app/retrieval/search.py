import asyncio
from dataclasses import dataclass
import time
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import set_rls_context
from app.retrieval.reranker import rerank_documents
from app.schemas.retrieval import RetrievalMode
from app.services.embeddings import embed_texts


@dataclass
class RetrievedChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    workspace_id: str
    title: str
    source_filename: str
    allowed_roles: list[str]
    chunk_index: int
    content: str
    score: float
    vector_rank: int | None = None
    fts_rank: int | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None


def _format_vector_literal(embedding: list[float]) -> str:
    return "[" + ",".join(f"{v:.8f}" for v in embedding) + "]"


VECTOR_SEARCH_SQL = text(
    """
    SELECT
        dc.id AS chunk_id,
        dc.document_id AS document_id,
        dc.workspace_id AS workspace_id,
        d.title AS title,
        d.source_filename AS source_filename,
        dc.allowed_roles AS allowed_roles,
        dc.chunk_index AS chunk_index,
        dc.content AS content,
        (1.0 - (dc.embedding <=> CAST(:query_vec AS vector))) AS score
    FROM document_chunks dc
    JOIN documents d ON d.id = dc.document_id
    WHERE dc.workspace_id = :workspace_id
      AND dc.allowed_roles && CAST(:roles AS text[])
    ORDER BY dc.embedding <=> CAST(:query_vec AS vector)
    LIMIT :limit
    """
)

FTS_SEARCH_SQL = text(
    """
    WITH q AS (
        SELECT array_to_string(
            ARRAY(
                SELECT lexeme
                FROM unnest(tsvector_to_array(to_tsvector('english', :query))) AS lexeme
            ),
            ' | '
        ) AS qstr
    )
    SELECT
        dc.id AS chunk_id,
        dc.document_id AS document_id,
        dc.workspace_id AS workspace_id,
        d.title AS title,
        d.source_filename AS source_filename,
        dc.allowed_roles AS allowed_roles,
        dc.chunk_index AS chunk_index,
        dc.content AS content,
        ts_rank_cd(dc.search_vector, to_tsquery('english', q.qstr)) AS score
    FROM document_chunks dc
    JOIN documents d ON d.id = dc.document_id
    CROSS JOIN q
    WHERE q.qstr <> ''
      AND dc.workspace_id = :workspace_id
      AND dc.allowed_roles && CAST(:roles AS text[])
      AND dc.search_vector @@ to_tsquery('english', q.qstr)
    ORDER BY score DESC, dc.id ASC
    LIMIT :limit
    """
)


async def vector_search(
    session: AsyncSession,
    *,
    query_embedding: list[float],
    workspace_id: str,
    roles: list[str],
    limit: int,
) -> list[RetrievedChunk]:
    """Run SQL pre-filtered pgvector cosine search with iterative HNSW scan enabled."""
    vec_literal = _format_vector_literal(query_embedding)
    await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order;"))
    rows = (
        await session.execute(
            VECTOR_SEARCH_SQL,
            {
                "query_vec": vec_literal,
                "workspace_id": workspace_id,
                "roles": roles,
                "limit": limit,
            },
        )
    ).mappings().all()

    return [
        RetrievedChunk(
            chunk_id=row["chunk_id"],
            document_id=row["document_id"],
            workspace_id=row["workspace_id"],
            title=row["title"],
            source_filename=row["source_filename"],
            allowed_roles=list(row["allowed_roles"]),
            chunk_index=row["chunk_index"],
            content=row["content"],
            score=float(row["score"]),
            vector_rank=rank,
        )
        for rank, row in enumerate(rows, start=1)
    ]


async def full_text_search(
    session: AsyncSession,
    *,
    query: str,
    workspace_id: str,
    roles: list[str],
    limit: int,
) -> list[RetrievedChunk]:
    """Run SQL pre-filtered PostgreSQL tsvector full-text search."""
    rows = (
        await session.execute(
            FTS_SEARCH_SQL,
            {
                "query": query,
                "workspace_id": workspace_id,
                "roles": roles,
                "limit": limit,
            },
        )
    ).mappings().all()

    return [
        RetrievedChunk(
            chunk_id=row["chunk_id"],
            document_id=row["document_id"],
            workspace_id=row["workspace_id"],
            title=row["title"],
            source_filename=row["source_filename"],
            allowed_roles=list(row["allowed_roles"]),
            chunk_index=row["chunk_index"],
            content=row["content"],
            score=float(row["score"]),
            fts_rank=rank,
        )
        for rank, row in enumerate(rows, start=1)
    ]


def reciprocal_rank_fusion(
    vector_results: list[RetrievedChunk],
    fts_results: list[RetrievedChunk],
    *,
    rrf_k: int = 60,
) -> list[RetrievedChunk]:
    """Deterministically fuse vector and full-text candidate rankings via RRF."""
    merged: dict[uuid.UUID, RetrievedChunk] = {}

    for rank, item in enumerate(vector_results, start=1):
        merged[item.chunk_id] = RetrievedChunk(
            chunk_id=item.chunk_id,
            document_id=item.document_id,
            workspace_id=item.workspace_id,
            title=item.title,
            source_filename=item.source_filename,
            allowed_roles=item.allowed_roles,
            chunk_index=item.chunk_index,
            content=item.content,
            score=0.0,
            vector_rank=rank,
            fts_rank=None,
            rrf_score=1.0 / (rrf_k + rank),
        )

    for rank, item in enumerate(fts_results, start=1):
        contribution = 1.0 / (rrf_k + rank)
        if item.chunk_id in merged:
            existing = merged[item.chunk_id]
            existing.fts_rank = rank
            existing.rrf_score = (existing.rrf_score or 0.0) + contribution
        else:
            merged[item.chunk_id] = RetrievedChunk(
                chunk_id=item.chunk_id,
                document_id=item.document_id,
                workspace_id=item.workspace_id,
                title=item.title,
                source_filename=item.source_filename,
                allowed_roles=item.allowed_roles,
                chunk_index=item.chunk_index,
                content=item.content,
                score=0.0,
                vector_rank=None,
                fts_rank=rank,
                rrf_score=contribution,
            )

    ranked = sorted(
        merged.values(),
        key=lambda c: (-(c.rrf_score or 0.0), str(c.chunk_id)),
    )
    for item in ranked:
        item.score = item.rrf_score or 0.0
    return ranked


async def retrieve(
    session: AsyncSession,
    *,
    query: str,
    workspace_id: str,
    roles: list[str],
    mode: RetrievalMode = "hybrid_rerank",
    top_k: int | None = None,
    candidate_k: int | None = None,
    query_embedding: list[float] | None = None,
    enable_reranker: bool | None = None,
) -> tuple[list[RetrievedChunk], float]:
    """Execute permission-aware retrieval in vector, hybrid, or hybrid_rerank mode.

    Returns (results, latency_ms).
    """
    settings = get_settings()
    resolved_top_k = top_k if top_k is not None else settings.retrieval_top_k
    resolved_candidate_k = (
        candidate_k if candidate_k is not None else settings.retrieval_candidate_k
    )
    resolved_candidate_k = max(resolved_candidate_k, resolved_top_k)
    use_reranker = settings.enable_reranker if enable_reranker is None else enable_reranker

    start = time.perf_counter()
    if query_embedding is None:
        # Offload synchronous CPU/ONNX embedding inference so the event loop stays responsive
        query_embedding = (await asyncio.to_thread(embed_texts, [query]))[0]

    async def _run_queries() -> tuple[list[RetrievedChunk], list[RetrievedChunk]]:
        await set_rls_context(session, workspace_id=workspace_id, roles=roles)
        vec_res = await vector_search(
            session,
            query_embedding=query_embedding,
            workspace_id=workspace_id,
            roles=roles,
            limit=resolved_top_k if mode == "vector" else resolved_candidate_k,
        )
        if mode == "vector":
            return vec_res, []
        fts_res = await full_text_search(
            session,
            query=query,
            workspace_id=workspace_id,
            roles=roles,
            limit=resolved_candidate_k,
        )
        return vec_res, fts_res

    if session.in_transaction():
        vec_candidates, fts_candidates = await _run_queries()
    else:
        async with session.begin():
            vec_candidates, fts_candidates = await _run_queries()

    if mode == "vector":
        results = vec_candidates
    else:
        fused = reciprocal_rank_fusion(
            vec_candidates,
            fts_candidates,
            rrf_k=settings.retrieval_rrf_k,
        )

        if mode == "hybrid" or (mode == "hybrid_rerank" and not use_reranker):
            results = fused[:resolved_top_k]
        elif mode == "hybrid_rerank":
            pool = fused[:resolved_candidate_k]
            if pool:
                # Offload synchronous CPU/ONNX cross-encoder inference so concurrent requests (/health) don't stall
                rerank_scores = await asyncio.to_thread(
                    rerank_documents, query, [c.content for c in pool]
                )
                for item, r_score in zip(pool, rerank_scores, strict=True):
                    item.rerank_score = r_score
                    item.score = r_score
                pool.sort(key=lambda c: (-(c.rerank_score or 0.0), str(c.chunk_id)))
            results = pool[:resolved_top_k]
        else:
            raise ValueError(f"Unsupported retrieval mode: {mode}")

    latency_ms = (time.perf_counter() - start) * 1000.0
    return results, latency_ms
