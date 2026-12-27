"""Benchmark cold-miss (with stage-by-stage profiling) vs. Redis semantic cache hit latency.

Measures real end-to-end latency on a clean PostgreSQL + Redis instance:
  - Cold miss stages: embed_ms, pg_search_ms, rerank_ms, cache_store_ms, total_ms
  - Warm semantic hit: embed + Redis cosine lookup (skipping reranker & LLM)
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from statistics import mean
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.config import get_settings
from app.db.session import AsyncSessionLocal, engine
from app.retrieval.reranker import rerank_documents
from app.retrieval.search import full_text_search, reciprocal_rank_fusion, vector_search
from app.services.embeddings import embed_texts
from app.services.semantic_cache import (
    invalidate_workspace_cache,
    lookup_semantic_cache,
    store_semantic_cache,
)

BENCH_QUERIES = [
    ("What is the rollback command for production querygate-api?", "What command rolls back production querygate-api?"),
    ("When does the Friday production deployment change freeze start?", "When does Friday prod deploy freeze begin?"),
    ("What is the API rate limit for authenticated engineer tokens?", "What rate limit do authenticated engineer tokens get?"),
    ("How many minutes to acknowledge a Sev-1 page?", "What is the Sev-1 page acknowledgment SLA in minutes?"),
    ("What caused the September 2025 Redis cache outage?", "Why did the September 2025 Redis outage happen?"),
]


async def main() -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    settings = get_settings()
    workspace = "ws_eng"
    roles = ["public_employee", "engineer"]
    await invalidate_workspace_cache(workspace)

    # Warm up local ONNX embedding & cross-encoder models BEFORE starting timers
    _ = embed_texts(["warmup query"])
    _ = rerank_documents("warmup query", ["warmup document text"])

    embed_ms_list: list[float] = []
    pg_search_ms_list: list[float] = []
    rerank_ms_list: list[float] = []
    store_ms_list: list[float] = []
    cold_total_list: list[float] = []
    warm_total_list: list[float] = []
    hits = 0

    for cold_q, warm_q in BENCH_QUERIES:
        t_start = time.perf_counter()

        # Stage 1: Embed
        t0 = time.perf_counter()
        qvec = embed_texts([cold_q])[0]
        embed_ms = (time.perf_counter() - t0) * 1000.0

        # Stage 2: PostgreSQL pre-filtered hybrid search (vector + FTS + RRF)
        t1 = time.perf_counter()
        async with AsyncSessionLocal() as session:
            async with session.begin():
                vec_res = await vector_search(
                    session,
                    query_embedding=qvec,
                    workspace_id=workspace,
                    roles=roles,
                    limit=settings.retrieval_candidate_k,
                )
                fts_res = await full_text_search(
                    session,
                    query=cold_q,
                    workspace_id=workspace,
                    roles=roles,
                    limit=settings.retrieval_candidate_k,
                )
        fused = reciprocal_rank_fusion(vec_res, fts_res, rrf_k=settings.retrieval_rrf_k)
        pool = fused[: settings.retrieval_candidate_k]
        pg_search_ms = (time.perf_counter() - t1) * 1000.0

        # Stage 3: Cross-encoder rerank
        t2 = time.perf_counter()
        scores = rerank_documents(cold_q, [c.content for c in pool])
        for item, s in zip(pool, scores, strict=True):
            item.rerank_score = s
            item.score = s
        pool.sort(key=lambda c: (-(c.rerank_score or 0.0), str(c.chunk_id)))
        rerank_ms = (time.perf_counter() - t2) * 1000.0

        # Stage 4: Redis semantic cache store
        t3 = time.perf_counter()
        await store_semantic_cache(
            workspace_id=workspace,
            roles=roles,
            query=cold_q,
            query_embedding=qvec,
            answer=f"Grounded answer from {pool[0].source_filename}.",
            citations=[],
        )
        store_ms = (time.perf_counter() - t3) * 1000.0
        total_ms = (time.perf_counter() - t_start) * 1000.0

        embed_ms_list.append(embed_ms)
        pg_search_ms_list.append(pg_search_ms)
        rerank_ms_list.append(rerank_ms)
        store_ms_list.append(store_ms)
        cold_total_list.append(total_ms)

        # Warm semantic lookup
        tw = time.perf_counter()
        wvec = embed_texts([warm_q])[0]
        cached = await lookup_semantic_cache(
            workspace_id=workspace,
            roles=roles,
            query_embedding=wvec,
        )
        warm_total_list.append((time.perf_counter() - tw) * 1000.0)
        if cached is not None:
            hits += 1

    await invalidate_workspace_cache(workspace)
    await engine.dispose()

    print(f"## Semantic Cache Benchmark (n={len(BENCH_QUERIES)} paraphrased pairs, threshold=0.95)\n")
    print("| Path | Avg Latency (ms) | LLM Calls |")
    print("|---|---:|---:|")
    print(f"| Cold miss (embed + hybrid_rerank + store) | {mean(cold_total_list):.1f} | {len(BENCH_QUERIES)}/{len(BENCH_QUERIES)} |")
    print(f"| Semantic cache hit (embed + Redis cosine) | {mean(warm_total_list):.1f} | {len(BENCH_QUERIES) - hits}/{len(BENCH_QUERIES)} |")
    print(f"\n- **Hit rate:** {hits}/{len(BENCH_QUERIES)}\n")
    print("### Cold-Miss Stage Breakdown (Average per Query)\n")
    print("| Stage | Avg (ms) |")
    print("|---|---:|")
    print(f"| `embed_ms` | {mean(embed_ms_list):.1f} |")
    print(f"| `pg_search_ms` (vector + FTS + RRF) | {mean(pg_search_ms_list):.1f} |")
    print(f"| `rerank_ms` (local cross-encoder) | {mean(rerank_ms_list):.1f} |")
    print(f"| `cache_store_ms` (Redis write) | {mean(store_ms_list):.1f} |")
    print(f"| `total_ms` | {mean(cold_total_list):.1f} |")


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
