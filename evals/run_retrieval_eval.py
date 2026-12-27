"""Reproducible retrieval benchmark on held-out evals/test.json.

Evaluates three real PostgreSQL retrieval modes:
  1. vector
  2. hybrid (pgvector + tsvector RRF, k=60)
  3. hybrid_rerank (hybrid RRF + local cross-encoder reranker)

Usage:
    python evals/run_retrieval_eval.py
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db.session import AsyncSessionLocal, engine
from app.retrieval.search import retrieve
from app.schemas.retrieval import RetrievalMode

TEST_EVAL_PATH = ROOT / "evals" / "test.json"
MANIFEST_PATH = ROOT / "data" / "corpus" / "manifest.json"
MODES: list[RetrievalMode] = ["vector", "hybrid", "hybrid_rerank"]
TOP_K = 5


def load_manifest_source_map() -> dict[str, str]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return {doc["id"]: Path(doc["path"]).name for doc in manifest["documents"]}


async def evaluate_mode(
    mode: RetrievalMode,
    questions: list[dict],
    id_to_filename: dict[str, str],
) -> dict[str, float | int]:
    recalls: list[float] = []
    reciprocal_ranks: list[float] = []
    latencies_ms: list[float] = []
    rbac_leaks = 0
    rbac_checked = 0

    for item in questions:
        async with AsyncSessionLocal() as session:
            chunks, latency_ms = await retrieve(
                session,
                query=item["question"],
                workspace_id=item["workspace_id"],
                roles=item["user_roles"],
                mode=mode,
                top_k=TOP_K,
            )
        latencies_ms.append(latency_ms)
        retrieved_files = [c.source_filename for c in chunks]

        if item.get("forbidden_doc_ids"):
            rbac_checked += 1
            forbidden_files = {id_to_filename[d] for d in item["forbidden_doc_ids"]}
            if any(f in forbidden_files for f in retrieved_files):
                rbac_leaks += 1

        if item["answerable"] and item["expected_source_files"]:
            expected = set(item["expected_source_files"])
            hit_files = expected.intersection(retrieved_files)
            recalls.append(len(hit_files) / len(expected))

            rr = 0.0
            for rank, fname in enumerate(retrieved_files, start=1):
                if fname in expected:
                    rr = 1.0 / rank
                    break
            reciprocal_ranks.append(rr)

    return {
        "mode": mode,
        "answerable_count": len(recalls),
        "recall_at_5": mean(recalls) if recalls else 0.0,
        "mrr": mean(reciprocal_ranks) if reciprocal_ranks else 0.0,
        "avg_latency_ms": mean(latencies_ms) if latencies_ms else 0.0,
        "rbac_checked": rbac_checked,
        "rbac_leaks": rbac_leaks,
    }


async def main() -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    data = json.loads(TEST_EVAL_PATH.read_text(encoding="utf-8"))
    questions = data["questions"]
    id_to_filename = load_manifest_source_map()

    rows = []
    for mode in MODES:
        metrics = await evaluate_mode(mode, questions, id_to_filename)
        rows.append(metrics)

    await engine.dispose()

    print(f"## Retrieval Benchmark (`evals/test.json`, n={len(questions)}, top_k={TOP_K})\n")
    print("| Mode | Recall@5 | MRR | RBAC Leaks | Avg Latency (ms) |")
    print("|---|---:|---:|---:|---:|")
    for r in rows:
        print(
            f"| `{r['mode']}` | {r['recall_at_5']:.4f} | {r['mrr']:.4f} "
            f"| {r['rbac_leaks']}/{r['rbac_checked']} | {r['avg_latency_ms']:.1f} |"
        )


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
