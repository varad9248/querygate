"""Tune ABSTENTION_THRESHOLD strictly on evals/dev.json.

Compares top hybrid_rerank cross-encoder scores on answerable vs. unanswerable
questions in evals/dev.json ONLY (never touches evals/test.json) and prints the
optimal threshold maximizing balanced accuracy (and F1 on abstention).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db.session import AsyncSessionLocal, engine
from app.retrieval.search import retrieve

DEV_EVAL_PATH = ROOT / "evals" / "dev.json"


async def main() -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    data = json.loads(DEV_EVAL_PATH.read_text(encoding="utf-8"))
    assert data["split"] == "dev", "Abstention tuning MUST only run on evals/dev.json!"
    questions = data["questions"]

    answerable_scores: list[float] = []
    unanswerable_scores: list[float] = []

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
        top_score = float(chunks[0].score) if chunks else -999.0
        if q["answerable"]:
            answerable_scores.append(top_score)
        else:
            unanswerable_scores.append(top_score)

    await engine.dispose()

    all_scores = sorted(set(answerable_scores + unanswerable_scores))
    # Evaluate midpoints between consecutive unique scores
    candidates = [all_scores[0] - 0.5]
    for a, b in zip(all_scores, all_scores[1:]):
        candidates.append((a + b) / 2.0)
    candidates.append(all_scores[-1] + 0.5)

    best = None
    for thresh in candidates:
        tp_abstain = sum(1 for s in unanswerable_scores if s < thresh)
        fn_abstain = len(unanswerable_scores) - tp_abstain
        tn_answer = sum(1 for s in answerable_scores if s >= thresh)
        fp_abstain = len(answerable_scores) - tn_answer

        abstain_recall = tp_abstain / len(unanswerable_scores) if unanswerable_scores else 0.0
        answer_recall = tn_answer / len(answerable_scores) if answerable_scores else 0.0
        balanced_acc = (abstain_recall + answer_recall) / 2.0
        total_acc = (tp_abstain + tn_answer) / len(questions)

        key = (balanced_acc, total_acc, answer_recall)
        if best is None or key > best["key"]:
            best = {
                "key": key,
                "threshold": round(thresh, 4),
                "balanced_acc": balanced_acc,
                "total_acc": total_acc,
                "abstain_recall": abstain_recall,
                "answer_recall": answer_recall,
                "tp_abstain": tp_abstain,
                "fn_abstain": fn_abstain,
                "tn_answer": tn_answer,
                "fp_abstain": fp_abstain,
            }

    print(f"## Abstention Threshold Tuning (`evals/dev.json`, n={len(questions)})\n")
    print(f"- Answerable top scores (n={len(answerable_scores)}): min={min(answerable_scores):.4f}, max={max(answerable_scores):.4f}")
    print(f"- Unanswerable top scores (n={len(unanswerable_scores)}): min={min(unanswerable_scores):.4f}, max={max(unanswerable_scores):.4f}")
    print(f"- **Recommended `ABSTENTION_THRESHOLD`: `{best['threshold']}`**")
    print(f"- Dev Balanced Accuracy: {best['balanced_acc']:.4f} ({best['total_acc']:.4f} overall)")
    print(f"- Dev Unanswerable Abstention Rate: {best['tp_abstain']}/{len(unanswerable_scores)} ({best['abstain_recall']:.4f})")
    print(f"- Dev Answerable Pass Rate: {best['tn_answer']}/{len(answerable_scores)} ({best['answer_recall']:.4f})")


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
