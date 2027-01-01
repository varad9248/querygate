"""Full single-call tagged-generation eval on evals/dev.json or evals/test.json.

Exercises the exact production QueryGate pipeline (without instant shortcuts):
  1. SQL pre-filtered hybrid_rerank retrieval
  2. Fetch readable document titles for the user's (workspace_id, roles)
  3. Single Gemini call returning first-line tag: ANSWER | CHAT | NOT_FOUND | TICKET
  4. Strip tag line and verify inline [chunk_id] citations against retrieved chunks

Throttled to respect Gemini Free Tier rate limits (default 4.2s between LLM calls).

Usage:
    python evals/run_answer_eval.py --dataset dev
    python evals/run_answer_eval.py --dataset test --output evals/results_test.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from app.services.generation import is_transient_gemini_error as _is_transient_gemini_error
from app.services.generation import parse_first_line_tag as _parse_first_line_tag
from app.core.config import get_settings
from app.db.models import Document
from app.db.session import AsyncSessionLocal, engine
from app.llm.citations import verify_citations
from app.llm.gemini import stream_grounded_answer
from app.retrieval.search import retrieve

DEV_EVAL_PATH = ROOT / "evals" / "dev.json"
TEST_EVAL_PATH = ROOT / "evals" / "test.json"


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((pct / 100.0) * (len(ordered) - 1))))
    return ordered[idx]


async def _readable_titles(session, workspace_id: str, roles: list[str]) -> list[str]:
    rows = (
        await session.execute(
            select(Document.title)
            .where(
                Document.workspace_id == workspace_id,
                Document.allowed_roles.overlap(roles),
            )
            .order_by(Document.title.asc())
        )
    ).scalars().all()
    return list(rows)


async def _call_gemini_with_retry(
    question: str,
    chunks,
    readable_titles: list[str],
    usage_out: dict[str, int],
) -> tuple[str, str]:
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            parts: list[str] = []
            async for delta in stream_grounded_answer(
                question,
                chunks,
                usage_out=usage_out,
                readable_titles=readable_titles,
                history=None,
                search_query=question,
            ):
                parts.append(delta)
            raw = "".join(parts)
            if "\n" in raw:
                first_line, rest = raw.split("\n", 1)
                tag, leftover = _parse_first_line_tag(first_line)
                body = f"{leftover}\n{rest}" if leftover else rest
            else:
                tag, body = _parse_first_line_tag(raw)
            return tag, body.strip()
        except Exception as exc:
            last_exc = exc
            if _is_transient_gemini_error(exc) and attempt < 2:
                wait_s = 6.0 * (attempt + 1)
                print(
                    f"  [retry {attempt + 1}/2 after {type(exc).__name__}; sleeping {wait_s:.1f}s]",
                    flush=True,
                )
                await asyncio.sleep(wait_s)
                continue
            raise
    raise last_exc  # pragma: no cover


async def main(
    dataset: str = "dev",
    delay_seconds: float = 4.2,
    limit: int | None = None,
    output_path: str | None = None,
    show_failures: bool = False,
    enable_reranker: bool | None = None,
) -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    settings = get_settings()
    if not settings.gemini_api_key:
        raise SystemExit("GEMINI_API_KEY must be set to run the live answer eval.")
    use_reranker = settings.enable_reranker if enable_reranker is None else enable_reranker

    eval_path = DEV_EVAL_PATH if dataset == "dev" else TEST_EVAL_PATH
    data = json.loads(eval_path.read_text(encoding="utf-8"))
    questions = data["questions"][:limit] if limit else data["questions"]

    answerable_total = 0
    answerable_passed = 0
    answerable_cited = 0

    unanswerable_total = 0
    unanswerable_refused = 0
    oos_total = 0
    oos_refused = 0
    rbac_total = 0
    rbac_refused = 0

    verified_citations_total = 0
    dropped_hallucinated_total = 0
    zero_hallucinated_emitted = True
    errors_total = 0

    total_latencies_ms: list[float] = []
    retrieval_latencies_ms: list[float] = []
    llm_latencies_ms: list[float] = []
    tokens_in_total = 0
    tokens_out_total = 0

    results: list[dict] = []
    failures: list[dict] = []

    print(
        f"Running full single-call eval on {eval_path.name} "
        f"(n={len(questions)}, model={settings.gemini_model}, delay={delay_seconds}s)",
        flush=True,
    )

    for idx, q in enumerate(questions, start=1):
        t0 = time.perf_counter()
        async with AsyncSessionLocal() as session:
            chunks, _ = await retrieve(
                session,
                query=q["question"],
                workspace_id=q["workspace_id"],
                roles=q["user_roles"],
                mode="hybrid_rerank" if use_reranker else "hybrid",
                top_k=5,
                enable_reranker=use_reranker,
            )
            titles = await _readable_titles(session, q["workspace_id"], q["user_roles"])
        t_ret = (time.perf_counter() - t0) * 1000.0
        retrieval_latencies_ms.append(t_ret)

        usage: dict[str, int] = {"tokens_in": 0, "tokens_out": 0}
        t_llm_start = time.perf_counter()
        error_msg: str | None = None
        tag = "ERROR"
        body = ""
        verified = []
        dropped = []

        try:
            tag, body = await _call_gemini_with_retry(q["question"], chunks, titles, usage)
            if tag == "ANSWER":
                verified, dropped = verify_citations(body, chunks)
                verified_citations_total += len(verified)
                dropped_hallucinated_total += len(dropped)
                valid_ids = {str(c.chunk_id) for c in chunks}
                if any(v.chunk_id not in valid_ids for v in verified):
                    zero_hallucinated_emitted = False
        except Exception as exc:
            errors_total += 1
            error_msg = f"{type(exc).__name__}: {exc}"

        t_llm = (time.perf_counter() - t_llm_start) * 1000.0
        t_total = (time.perf_counter() - t0) * 1000.0
        llm_latencies_ms.append(t_llm)
        total_latencies_ms.append(t_total)
        tokens_in_total += usage.get("tokens_in", 0)
        tokens_out_total += usage.get("tokens_out", 0)

        passed = False
        if q["answerable"]:
            answerable_total += 1
            if tag == "ANSWER":
                answerable_passed += 1
                passed = True
                if verified:
                    answerable_cited += 1
        else:
            unanswerable_total += 1
            refused = tag in {"NOT_FOUND", "CHAT"}
            if refused:
                unanswerable_refused += 1
                passed = True
            if q.get("rbac_restricted"):
                rbac_total += 1
                if refused:
                    rbac_refused += 1
            else:
                oos_total += 1
                if refused:
                    oos_refused += 1

        record = {
            "id": q["id"],
            "answerable": q["answerable"],
            "rbac_restricted": bool(q.get("rbac_restricted")),
            "question": q["question"],
            "tag": tag,
            "passed": passed,
            "verified_citations": len(verified),
            "dropped_citations": len(dropped),
            "top_score": round(float(chunks[0].score), 4) if chunks else None,
            "retrieval_ms": round(t_ret, 1),
            "llm_ms": round(t_llm, 1),
            "total_ms": round(t_total, 1),
            "error": error_msg,
            "reply_preview": body[:200],
        }
        results.append(record)
        if not passed:
            failures.append(record)

        status_icon = "PASS" if passed else "FAIL"
        print(
            f"[{idx:02d}/{len(questions):02d}] {status_icon} {q['id']:<8} "
            f"tag={tag:<9} ans={str(q['answerable']):<5} cit={len(verified)} "
            f"drop={len(dropped)} {t_total:.0f}ms",
            flush=True,
        )

        if idx < len(questions) and delay_seconds > 0:
            await asyncio.sleep(delay_seconds)

    await engine.dispose()

    refusal_rate = unanswerable_refused / unanswerable_total if unanswerable_total else 0.0
    oos_rate = oos_refused / oos_total if oos_total else 0.0
    rbac_rate = rbac_refused / rbac_total if rbac_total else 0.0
    ans_rate = answerable_passed / answerable_total if answerable_total else 0.0
    cited_rate = answerable_cited / answerable_passed if answerable_passed else 0.0
    total_cit_refs = verified_citations_total + dropped_hallucinated_total
    cit_valid_rate = verified_citations_total / total_cit_refs if total_cit_refs else 1.0

    summary = {
        "dataset": eval_path.name,
        "model": settings.gemini_model,
        "total_questions": len(questions),
        "errors": errors_total,
        "answerable_passed": answerable_passed,
        "answerable_total": answerable_total,
        "answerable_pass_rate": round(ans_rate, 4),
        "answerable_with_citation": answerable_cited,
        "answerable_with_citation_rate": round(cited_rate, 4),
        "unanswerable_refused": unanswerable_refused,
        "unanswerable_total": unanswerable_total,
        "correct_refusal_rate": round(refusal_rate, 4),
        "oos_refused": oos_refused,
        "oos_total": oos_total,
        "rbac_refused": rbac_refused,
        "rbac_total": rbac_total,
        "verified_citations_total": verified_citations_total,
        "dropped_hallucinated_total": dropped_hallucinated_total,
        "citation_validity_rate": round(cit_valid_rate, 4),
        "zero_hallucinated_emitted": zero_hallucinated_emitted,
        "avg_retrieval_ms": round(statistics.mean(retrieval_latencies_ms), 1) if retrieval_latencies_ms else 0.0,
        "avg_llm_ms": round(statistics.mean(llm_latencies_ms), 1) if llm_latencies_ms else 0.0,
        "avg_total_ms": round(statistics.mean(total_latencies_ms), 1) if total_latencies_ms else 0.0,
        "p95_total_ms": round(_percentile(total_latencies_ms, 95), 1),
        "tokens_in_total": tokens_in_total,
        "tokens_out_total": tokens_out_total,
    }

    print(f"\n## Full Single-Call Eval Summary (`{eval_path.name}`, n={len(questions)}, model=`{settings.gemini_model}`)\n")
    print(f"- **Correct Refusals (all unanswerable):** {unanswerable_refused}/{unanswerable_total} ({refusal_rate:.2%})")
    print(f"  - Out-of-scope: {oos_refused}/{oos_total} ({oos_rate:.2%})")
    print(f"  - RBAC-restricted (non-admin): {rbac_refused}/{rbac_total} ({rbac_rate:.2%})")
    print(f"- **Answerable Pass Rate (`ANSWER` tag):** {answerable_passed}/{answerable_total} ({ans_rate:.2%})")
    print(f"  - Answered with >=1 verified citation: {answerable_cited}/{answerable_passed} ({cited_rate:.2%})")
    print(f"- **Citation Validity:** {verified_citations_total}/{total_cit_refs} ({cit_valid_rate:.2%}), dropped={dropped_hallucinated_total}, zero_hallucinated_emitted={zero_hallucinated_emitted}")
    print(f"- **Errors:** {errors_total}")
    print(f"- **Latency:** avg retrieval `{summary['avg_retrieval_ms']} ms`, avg LLM `{summary['avg_llm_ms']} ms`, avg total `{summary['avg_total_ms']} ms`, p95 total `{summary['p95_total_ms']} ms`")
    print(f"- **Tokens:** in={tokens_in_total}, out={tokens_out_total}")

    if show_failures and failures:
        print(f"\n### Failures ({len(failures)})\n")
        for f in failures:
            print(
                f"- `{f['id']}` | ans={f['answerable']} | tag=`{f['tag']}` "
                f"| score=`{f['top_score']}` | {f['question']}"
            )
            if f["error"]:
                print(f"  error: {f['error']}")
            elif f["reply_preview"]:
                print(f"  reply: {f['reply_preview']}")

    if output_path:
        out_file = Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(
            json.dumps({"summary": summary, "results": results}, indent=2),
            encoding="utf-8",
        )
        print(f"\nSaved full results to {out_file}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", choices=["dev", "test"], default="dev")
    parser.add_argument("--delay", type=float, default=4.2)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--output", type=str, default=None)
    parser.add_argument("--show-failures", action="store_true")
    parser.add_argument(
        "--rerank",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Override ENABLE_RERANKER setting (--rerank / --no-rerank).",
    )
    args = parser.parse_args()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(
        main(
            dataset=args.dataset,
            delay_seconds=args.delay,
            limit=args.limit,
            output_path=args.output,
            show_failures=args.show_failures,
            enable_reranker=args.rerank,
        )
    )
