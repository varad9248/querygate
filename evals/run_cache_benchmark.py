"""Benchmark cold-miss vs. role-scoped Redis semantic cache hit latency.

Measures real end-to-end latency on live PostgreSQL + Redis for:
  - Cold miss (embed + hybrid_rerank + cache store)
  - Warm semantic hit (embed + Redis cosine lookup, skipping reranker & LLM)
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

from app.db.session import AsyncSessionLocal, engine
from app.retrieval.reranker import rerank_documents
from app.retrieval.search import retrieve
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

    workspace = "ws_eng"
    roles = ["public_employee", "engineer"]
    await invalidate_workspace_cache(workspace)

    # Warm up local ONNX embedding & cross-encoder models BEFORE starting timers
    _ = embed_texts(["warmup query"])
    _ = rerank_documents("warmup query", ["warmup document text"])

    cold_latencies: list[float] = []
    warm_latencies: list[float] = []
    hits = 0

    for cold_q, warm_q in BENCH_QUERIES:
        t0 = time.perf_counter()
        qvec = embed_texts([cold_q])[0]
        async with AsyncSessionLocal() as session:
            chunks, _ = await retrieve(
                session,
                query=cold_q,
                workspace_id=workspace,
                roles=roles,
                mode="hybrid_rerank",
                top_k=5,
            )
        await store_semantic_cache(
            workspace_id=workspace,
            roles=roles,
            query=cold_q,
            query_embedding=qvec,
            answer=f"Grounded answer from {chunks[0].source_filename}.",
            citations=[],
        )
        cold_latencies.append((time.perf_counter() - t0) * 1000.0)

        t1 = time.perf_counter()
        wvec = embed_texts([warm_q])[0]
        cached = await lookup_semantic_cache(
            workspace_id=workspace,
            roles=roles,
            query_embedding=wvec,
        )
        warm_latencies.append((time.perf_counter() - t1) * 1000.0)
        if cached is not None:
            hits += 1

    await invalidate_workspace_cache(workspace)
    await engine.dispose()

    avg_cold = mean(cold_latencies)
    avg_warm = mean(warm_latencies)
    speedup = avg_cold / avg_warm if avg_warm else 0.0
    llm_saved_pct = (hits / len(BENCH_QUERIES)) * 100.0

    print(f"## Semantic Cache Benchmark (n={len(BENCH_QUERIES)} paraphrased pairs, threshold=0.95)\n")
    print("| Path | Avg Latency (ms) | LLM Calls |")
    print("|---|---:|---:|")
    print(f"| Cold miss (embed + hybrid_rerank + store) | {avg_cold:.1f} | {len(BENCH_QUERIES)}/{len(BENCH_QUERIES)} |")
    print(f"| Semantic cache hit (embed + Redis cosine) | {avg_warm:.1f} | {len(BENCH_QUERIES) - hits}/{len(BENCH_QUERIES)} |")
    print(f"\n- **Hit rate:** {hits}/{len(BENCH_QUERIES)} ({llm_saved_pct:.0f}% LLM calls saved)")
    print(f"- **Retrieval speedup:** {speedup:.1f}x faster on cache hit")


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
