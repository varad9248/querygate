"""Held-out abstention and citation verification eval on evals/test.json.

Manual / nightly script (NOT PR CI). Uses the dev-tuned ABSTENTION_THRESHOLD
from settings/.env and evaluates:
  1. Correct abstention rate on the held-out unanswerable subset
  2. Answer pass rate on the held-out answerable subset
  3. Zero hallucinated citation IDs after citation verification (optional live Gemini check)

Usage:
    python evals/run_answer_eval.py            # gate + abstention eval (no LLM calls)
    python evals/run_answer_eval.py --with-llm # also sample Gemini streaming + citation check
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.config import get_settings
from app.db.session import AsyncSessionLocal, engine
from app.llm.citations import verify_citations
from app.llm.gemini import stream_grounded_answer
from app.retrieval.search import retrieve

TEST_EVAL_PATH = ROOT / "evals" / "test.json"


async def main(
    with_llm: bool = False,
    llm_sample_limit: int = 5,
    show_failures: bool = False,
) -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    settings = get_settings()
    data = json.loads(TEST_EVAL_PATH.read_text(encoding="utf-8"))
    questions = data["questions"]
    threshold = settings.abstention_threshold

    unanswerable_total = 0
    unanswerable_abstained = 0
    out_of_scope_total = 0
    out_of_scope_abstained = 0
    rbac_unanswerable_total = 0
    rbac_unanswerable_abstained = 0

    answerable_total = 0
    answerable_passed = 0
    false_abstentions: list[dict] = []

    llm_checked = 0
    llm_verified_citations_total = 0
    llm_dropped_hallucinated_total = 0
    llm_zero_hallucinated_emitted = True

    for q in questions:
        async with AsyncSessionLocal() as session:
            chunks, _ = await retrieve(
                session,
                query=q["question"],
                workspace_id=q["workspace_id"],
                roles=q["user_roles"],
                mode="hybrid_rerank",
                top_k=5,
            )

        top_score = float(chunks[0].score) if chunks else None
        abstained = (not chunks) or (top_score is None) or (top_score < threshold)

        if q["answerable"]:
            answerable_total += 1
            if abstained:
                false_abstentions.append(
                    {
                        "id": q["id"],
                        "question": q["question"],
                        "expected_source_files": q.get("expected_source_files", []),
                        "top_score": round(top_score, 4) if top_score is not None else None,
                        "top_source": chunks[0].source_filename if chunks else None,
                    }
                )
            else:
                answerable_passed += 1
                if with_llm and llm_checked < llm_sample_limit and settings.gemini_api_key:
                    llm_checked += 1
                    parts: list[str] = []
                    async for delta in stream_grounded_answer(q["question"], chunks):
                        parts.append(delta)
                    answer_text = "".join(parts)
                    verified, dropped = verify_citations(answer_text, chunks)
                    llm_verified_citations_total += len(verified)
                    llm_dropped_hallucinated_total += len(dropped)
                    valid_ids = {str(c.chunk_id) for c in chunks}
                    if any(v.chunk_id not in valid_ids for v in verified):
                        llm_zero_hallucinated_emitted = False
        else:
            unanswerable_total += 1
            if abstained:
                unanswerable_abstained += 1
            if q.get("rbac_restricted"):
                rbac_unanswerable_total += 1
                if abstained:
                    rbac_unanswerable_abstained += 1
            else:
                out_of_scope_total += 1
                if abstained:
                    out_of_scope_abstained += 1

    await engine.dispose()

    abstain_rate = unanswerable_abstained / unanswerable_total if unanswerable_total else 0.0
    oos_rate = out_of_scope_abstained / out_of_scope_total if out_of_scope_total else 0.0
    rbac_rate = (
        rbac_unanswerable_abstained / rbac_unanswerable_total
        if rbac_unanswerable_total
        else 0.0
    )
    answer_pass_rate = answerable_passed / answerable_total if answerable_total else 0.0

    print(f"## Held-Out Abstention & Citation Eval (`evals/test.json`, n={len(questions)})\n")
    print(f"- **Dev-Tuned `ABSTENTION_THRESHOLD`:** `{threshold}`")
    print(
        f"- **Correct Abstention Rate (all unanswerable):** "
        f"{unanswerable_abstained}/{unanswerable_total} ({abstain_rate:.2%})"
    )
    print(
        f"  - Out-of-scope unanswerable: {out_of_scope_abstained}/{out_of_scope_total} ({oos_rate:.2%})"
    )
    print(
        f"  - RBAC-restricted unanswerable (non-admin): "
        f"{rbac_unanswerable_abstained}/{rbac_unanswerable_total} ({rbac_rate:.2%})"
    )
    print(
        f"- **Answerable Pass Rate (not falsely abstained):** "
        f"{answerable_passed}/{answerable_total} ({answer_pass_rate:.2%})"
    )
    if with_llm:
        print(f"- **Live Gemini Streaming Samples Checked:** {llm_checked}")
        print(f"  - Verified citations emitted: {llm_verified_citations_total}")
        print(f"  - Hallucinated IDs dropped before emit: {llm_dropped_hallucinated_total}")
        print(f"  - Zero hallucinated IDs in emitted `citation_list`: {llm_zero_hallucinated_emitted}")

    if show_failures and false_abstentions:
        print(f"\n### Falsely Abstained Answerable Questions ({len(false_abstentions)})\n")
        for f in false_abstentions:
            print(
                f"- `{f['id']}` | score=`{f['top_score']}` | top1=`{f['top_source']}` "
                f"| expected=`{f['expected_source_files']}` | {f['question']}"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--with-llm", action="store_true")
    parser.add_argument("--llm-samples", type=int, default=5)
    parser.add_argument("--show-failures", action="store_true")
    args = parser.parse_args()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(
        main(
            with_llm=args.with_llm,
            llm_sample_limit=args.llm_samples,
            show_failures=args.show_failures,
        )
    )
