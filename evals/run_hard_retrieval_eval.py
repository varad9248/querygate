"""Run 3-mode retrieval benchmark on the 216-document hard dataset in an isolated DB.

Creates/uses `querygate_hard_eval` so neither `querygate` nor `querygate_test` is modified.

Usage:
    python evals/run_hard_retrieval_eval.py
"""

from __future__ import annotations

import asyncio
import json
import math
import os
from pathlib import Path
from statistics import mean
import sys
from urllib.parse import urlparse, urlunparse

import psycopg
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.config import get_settings

BASE_DB_URL = get_settings().database_url
PARSED = urlparse(BASE_DB_URL)
HARD_DB_URL = urlunparse(PARSED._replace(path="/querygate_hard_eval"))
os.environ["DATABASE_URL"] = HARD_DB_URL
get_settings.cache_clear()

from app.db.migrate import upgrade_head_sync  # noqa: E402
from app.db.models import Document, DocumentChunk  # noqa: E402
from app.db.session import AsyncSessionLocal, engine, set_rls_bypass  # noqa: E402
from app.retrieval.search import retrieve  # noqa: E402
from app.schemas.retrieval import RetrievalMode  # noqa: E402
from app.services.embeddings import embed_texts  # noqa: E402
from app.services.ingestion import compute_content_hash  # noqa: E402

CORPUS_PATH = ROOT / "evals" / "datasets" / "hard_corpus.json"
QUESTIONS_PATH = ROOT / "evals" / "datasets" / "hard_questions.json"
REPORT_PATH = ROOT / "evals" / "datasets" / "hard_benchmark_report.md"
MODES: list[RetrievalMode] = ["vector", "hybrid", "hybrid_rerank"]
TOP_K = 5


def _ensure_hard_db() -> None:
    sync_url = HARD_DB_URL.replace("postgresql+psycopg://", "postgresql://")
    p = urlparse(sync_url)
    admin_url = urlunparse(p._replace(path="/postgres"))
    with psycopg.connect(admin_url, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", ("querygate_hard_eval",)
        ).fetchone()
        if not exists:
            conn.execute('CREATE DATABASE "querygate_hard_eval"')


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[idx]


async def _seed_hard_corpus(docs: list[dict]) -> dict[str, str]:
    id_to_filename: dict[str, str] = {d["id"]: d["source_filename"] for d in docs}
    async with AsyncSessionLocal() as session:
        existing_count = (
            await session.execute(text("SELECT count(*) FROM documents"))
        ).scalar_one()
        if existing_count == len(docs):
            print(f"querygate_hard_eval already seeded with {existing_count} docs.", flush=True)
            return id_to_filename

        await session.execute(text("TRUNCATE TABLE document_chunks, documents RESTART IDENTITY CASCADE"))
        await set_rls_bypass(session)

        print(f"Embedding {len(docs)} hard corpus documents in batches...", flush=True)
        batch_size = 32
        for start in range(0, len(docs), batch_size):
            batch = docs[start : start + batch_size]
            vectors = embed_texts([d["content"] for d in batch])
            for d, vec in zip(batch, vectors, strict=True):
                doc_row = Document(
                    workspace_id=d["workspace_id"],
                    title=d["title"],
                    source_filename=d["source_filename"],
                    content_hash=compute_content_hash(d["content"]),
                    allowed_roles=sorted(set(d["allowed_roles"])),
                    raw_content=d["content"],
                    status="ready",
                )
                session.add(doc_row)
                await session.flush()
                session.add(
                    DocumentChunk(
                        document_id=doc_row.id,
                        workspace_id=d["workspace_id"],
                        allowed_roles=sorted(set(d["allowed_roles"])),
                        chunk_index=0,
                        content=d["content"],
                        token_count=min(400, max(1, len(d["content"].split()))),
                        embedding=vec,
                    )
                )
            await session.flush()
        await session.commit()
    print(f"Seeded {len(docs)} documents into querygate_hard_eval.", flush=True)
    return id_to_filename


async def _evaluate_mode(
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
                enable_reranker=(mode == "hybrid_rerank"),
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
        "p50_ms": _percentile(latencies_ms, 50.0),
        "p95_ms": _percentile(latencies_ms, 95.0),
        "rbac_checked": rbac_checked,
        "rbac_leaks": rbac_leaks,
    }


async def main() -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    _ensure_hard_db()
    upgrade_head_sync(HARD_DB_URL)

    corpus = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
    qdata = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    docs = corpus["documents"]
    questions = qdata["questions"]

    id_to_filename = await _seed_hard_corpus(docs)

    rows = []
    for mode in MODES:
        print(f"Benchmarking mode={mode} on {len(questions)} questions...", flush=True)
        rows.append(await _evaluate_mode(mode, questions, id_to_filename))

    await engine.dispose()

    ans_n = rows[0]["answerable_count"]
    rbac_n = rows[0]["rbac_checked"]
    lines = [
        f"# Hard 216-Document Retrieval Benchmark (`evals/datasets/`)",
        "",
        f"- **Corpus:** {len(docs)} documents across 3 workspaces (`ws_acme`, `ws_cloud`, `ws_global`) and 5 roles (`employee`, `manager`, `hr`, `finance`, `admin`)",
        f"- **Questions:** {len(questions)} total ({ans_n} answerable, {rbac_n} RBAC negative probes)",
        f"- **Hard distractors:** 2024/2025/2026 versioned policies, US/India/EU regional conflicts, confusable acronyms/tiers (`QGS-*`, `ARC-*`, `IAM-*`, `DR-*`, `KMS-*`, `SLA-*`)",
        f"- **Database:** isolated `querygate_hard_eval` (`pgvector` v0.8.0+ + `tsvector` GIN, `top_k={TOP_K}`)",
        "",
        "| Mode | Recall@5 | MRR | p50 Latency (ms) | p95 Latency (ms) | RBAC Leaks |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(
            f"| `{r['mode']}` | {r['recall_at_5']:.4f} | {r['mrr']:.4f} "
            f"| {r['p50_ms']:.1f} | {r['p95_ms']:.1f} | {r['rbac_leaks']}/{r['rbac_checked']} |"
        )
    report_text = "\n".join(lines) + "\n"
    REPORT_PATH.write_text(report_text, encoding="utf-8")
    print("\n" + report_text)
    print(f"Saved report to {REPORT_PATH}")


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
