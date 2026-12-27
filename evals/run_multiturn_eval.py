"""Multi-turn query rewriting benchmark on evals/multiturn.json.

Compares hybrid_rerank Recall@5 WITHOUT query rewriting vs. WITH Gemini
contextual query rewriting against live PostgreSQL.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from statistics import mean
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db.session import AsyncSessionLocal, engine
from app.llm.rewriter import ChatHistoryTurn, rewrite_query_with_history
from app.retrieval.search import retrieve

MULTITURN_PATH = ROOT / "evals" / "multiturn.json"


async def main() -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    cases = json.loads(MULTITURN_PATH.read_text(encoding="utf-8"))["cases"]
    raw_hits: list[float] = []
    rewritten_hits: list[float] = []
    raw_mrr: list[float] = []
    rewritten_mrr: list[float] = []

    print(f"## Multi-Turn Query Rewriting Eval (`evals/multiturn.json`, n={len(cases)})\n")
    for case in cases:
        expected = set(case["expected_source_files"])
        history = [ChatHistoryTurn(**h) for h in case["history"]]

        async with AsyncSessionLocal() as session:
            raw_chunks, _ = await retrieve(
                session,
                query=case["follow_up"],
                workspace_id=case["workspace_id"],
                roles=case["user_roles"],
                mode="hybrid_rerank",
                top_k=5,
            )
        raw_files = [c.source_filename for c in raw_chunks]
        raw_hits.append(1.0 if expected.intersection(raw_files) else 0.0)
        raw_mrr.append(
            next((1.0 / i for i, f in enumerate(raw_files, 1) if f in expected), 0.0)
        )

        rewritten = await rewrite_query_with_history(case["follow_up"], history)
        async with AsyncSessionLocal() as session:
            rw_chunks, _ = await retrieve(
                session,
                query=rewritten,
                workspace_id=case["workspace_id"],
                roles=case["user_roles"],
                mode="hybrid_rerank",
                top_k=5,
            )
        rw_files = [c.source_filename for c in rw_chunks]
        rewritten_hits.append(1.0 if expected.intersection(rw_files) else 0.0)
        rewritten_mrr.append(
            next((1.0 / i for i, f in enumerate(rw_files, 1) if f in expected), 0.0)
        )

    await engine.dispose()

    print("| Strategy | Recall@5 | MRR |")
    print("|---|---:|---:|")
    print(f"| Without rewriting | {mean(raw_hits):.4f} | {mean(raw_mrr):.4f} |")
    print(f"| With Gemini rewriting | {mean(rewritten_hits):.4f} | {mean(rewritten_mrr):.4f} |")


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
