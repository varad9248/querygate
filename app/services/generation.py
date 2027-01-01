"""Single-call tagged SSE generation pipeline for /query/stream."""

import asyncio
from collections.abc import AsyncIterator
import json
import logging
import re
import time

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.llm.citations import verify_citations
from app.llm.gemini import stream_grounded_answer
from app.llm.rewriter import ChatHistoryTurn, rewrite_query_with_history
from app.retrieval.search import retrieve
from app.schemas.auth import CurrentUser
from app.schemas.sdui import (
    AbstainNoticeComponent,
    AnswerComponent,
    ApprovalCardComponent,
    CitationItem,
    CitationListComponent,
    ErrorComponent,
    format_sse_event,
)
from app.services.approvals import (
    build_ticket_payload,
    detect_create_ticket_intent,
    propose_create_ticket,
)
from app.services.embeddings import embed_texts
from app.services.rate_limit import increment_global_daily_llm_count
from app.services.routing import (
    build_my_access_reply,
    get_friendly_reply,
    get_readable_documents,
    is_my_access_query,
)
from app.services.semantic_cache import lookup_semantic_cache, store_semantic_cache
from app.services.telemetry import record_query_log

logger = logging.getLogger("querygate.generation")

VALID_FIRST_LINE_TAGS = {"ANSWER", "CHAT", "NOT_FOUND", "TICKET"}


def sse_status(step: str) -> str:
    """Out-of-band progress event for the UI's collapsible reasoning steps panel."""
    return f"event: status\ndata: {json.dumps({'step': step})}\n\n"


def is_transient_gemini_error(exc: Exception) -> bool:
    text = str(exc)
    lowered = text.lower()
    return (
        isinstance(exc, asyncio.TimeoutError)
        or "503" in text
        or "429" in text
        or "UNAVAILABLE" in text
        or "RESOURCE_EXHAUSTED" in text
        or "quota" in lowered
        or "timeout" in lowered
    )


def parse_first_line_tag(first_line: str) -> tuple[str, str]:
    """Return (tag, remainder_if_not_a_tag). Missing/unknown tags default to ANSWER."""
    stripped = first_line.strip()
    upper = stripped.upper()
    if upper in VALID_FIRST_LINE_TAGS:
        return upper, ""
    match = re.match(r"^(ANSWER|CHAT|NOT_FOUND|TICKET)(?:[:\s—-]+(.*))?$", stripped, re.IGNORECASE)
    if match:
        return match.group(1).upper(), (match.group(2) or "").strip()
    return "ANSWER", first_line


async def stream_query_events(
    *,
    query: str,
    top_k: int,
    history: list[ChatHistoryTurn],
    user: CurrentUser,
    db: AsyncSession,
    settings: Settings,
) -> AsyncIterator[str]:
    """Execute the end-to-end query flow and yield SSE-formatted SDUI events."""
    start_ts = time.perf_counter()
    ttft_ms: float | None = None
    top_score: float | None = None
    abstained = False
    cache_hit = False
    usage: dict[str, int] = {"tokens_in": 0, "tokens_out": 0}
    sent_any_text = False

    try:
        greeting = get_friendly_reply(query, user.workspace_id)
        if greeting is not None:
            yield sse_status(
                f"Responding directly for workspace {user.workspace_id} (no document lookup needed)"
            )
            ttft_ms = (time.perf_counter() - start_ts) * 1000.0
            sent_any_text = True
            yield format_sse_event(AnswerComponent(delta=greeting, done=False))
            yield format_sse_event(AnswerComponent(delta="", done=True))
            return

        if is_my_access_query(query):
            yield sse_status("Reading your verified JWT claims and authorized documents…")
            access_reply = await build_my_access_reply(db, user)
            ttft_ms = (time.perf_counter() - start_ts) * 1000.0
            sent_any_text = True
            yield format_sse_event(AnswerComponent(delta=access_reply, done=False))
            yield format_sse_event(AnswerComponent(delta="", done=True))
            return

        effective_query = query.strip()
        if history:
            yield sse_status("Rewriting follow-up question using recent conversation context…")
            await increment_global_daily_llm_count()
            rewritten = await rewrite_query_with_history(
                effective_query, history, timeout_seconds=5.0
            )
            if rewritten and rewritten.lower() != effective_query.lower():
                effective_query = rewritten
                yield sse_status(f'Standalone search query: "{effective_query}"')

        is_ticket_regex = detect_create_ticket_intent(query)
        # Compute embedding once and reuse across semantic cache lookup and vector retrieval
        query_embedding = (await asyncio.to_thread(embed_texts, [effective_query]))[0]

        if not is_ticket_regex and settings.semantic_cache_enabled:
            cached = await lookup_semantic_cache(
                workspace_id=user.workspace_id,
                roles=user.roles,
                query_embedding=query_embedding,
            )
            if cached is not None:
                cache_hit = True
                yield sse_status(
                    f"Semantic cache hit (similarity {cached.similarity:.2f}) — skipping retrieval & LLM"
                )
                ttft_ms = (time.perf_counter() - start_ts) * 1000.0
                sent_any_text = True
                yield format_sse_event(AnswerComponent(delta=cached.answer, done=False))
                yield format_sse_event(AnswerComponent(delta="", done=True))
                yield format_sse_event(
                    CitationListComponent(
                        citations=[CitationItem(**c) for c in cached.citations],
                        dropped_hallucinated_ids=[],
                    )
                )
                return

        yield sse_status(
            f"Searching authorized documents in {user.workspace_id} (vector + keyword hybrid)…"
        )
        retrieval_mode = "hybrid_rerank" if settings.enable_reranker else "hybrid"
        chunks, _ = await retrieve(
            db,
            query=effective_query,
            workspace_id=user.workspace_id,
            roles=user.roles,
            mode=retrieval_mode,
            top_k=top_k,
            query_embedding=query_embedding,
            enable_reranker=settings.enable_reranker,
        )
        top_score = float(chunks[0].score) if chunks else None
        readable_titles = [title for title, _ in await get_readable_documents(db, user)]

        yield sse_status(
            f"Retrieved {len(chunks)} authorized chunks — generating response with {settings.gemini_model}…"
        )

        # Single generation call with 1 retry on transient 503/429/timeout before any text is sent
        tag = "ANSWER"
        body_parts: list[str] = []

        for attempt in range(2):
            try:
                await increment_global_daily_llm_count()
                token_stream = stream_grounded_answer(
                    query,
                    chunks,
                    usage_out=usage,
                    readable_titles=readable_titles,
                    history=history,
                    search_query=effective_query,
                )

                header_buffer = ""
                tag_resolved = False

                async for delta in token_stream:
                    if not tag_resolved:
                        header_buffer += delta
                        if "\n" not in header_buffer:
                            continue
                        first_line, rest = header_buffer.split("\n", 1)
                        tag, leftover = parse_first_line_tag(first_line)
                        tag_resolved = True
                        initial_body = f"{leftover}\n{rest}" if leftover else rest
                        if tag != "NOT_FOUND" and tag != "TICKET" and initial_body:
                            if ttft_ms is None:
                                ttft_ms = (time.perf_counter() - start_ts) * 1000.0
                            body_parts.append(initial_body)
                            sent_any_text = True
                            yield format_sse_event(
                                AnswerComponent(delta=initial_body, done=False)
                            )
                        elif tag == "TICKET" and initial_body:
                            body_parts.append(initial_body)
                    elif tag == "TICKET":
                        # Buffer TICKET body until we verify whether explicit regex also matched
                        body_parts.append(delta)
                    elif tag != "NOT_FOUND":
                        if ttft_ms is None:
                            ttft_ms = (time.perf_counter() - start_ts) * 1000.0
                        body_parts.append(delta)
                        sent_any_text = True
                        yield format_sse_event(AnswerComponent(delta=delta, done=False))

                if not tag_resolved and header_buffer:
                    tag, leftover = parse_first_line_tag(header_buffer)
                    tag_resolved = True
                    if tag == "TICKET" and leftover:
                        body_parts.append(leftover)
                    elif tag != "NOT_FOUND" and leftover:
                        if ttft_ms is None:
                            ttft_ms = (time.perf_counter() - start_ts) * 1000.0
                        body_parts.append(leftover)
                        sent_any_text = True
                        yield format_sse_event(AnswerComponent(delta=leftover, done=False))

                break
            except Exception as exc:
                if not sent_any_text and attempt == 0 and is_transient_gemini_error(exc):
                    logger.warning(
                        "Transient Gemini error on attempt 1; retrying once: %s",
                        type(exc).__name__,
                    )
                    await asyncio.sleep(1.0)
                    continue
                raise

        # Only trigger approval card when the user's CURRENT message explicitly requests a ticket;
        # never let conversation history bleed or a spoofed LLM TICKET tag create an approval card.
        is_ticket = is_ticket_regex
        if tag == "TICKET" and not is_ticket_regex:
            confirm_msg = (
                "It looks like you might want to open a ticket. "
                "Please confirm by asking explicitly (for example: 'Create a ticket for ...') "
                "and I'll queue it for your approval."
            )
            ttft_ms = (time.perf_counter() - start_ts) * 1000.0
            sent_any_text = True
            yield format_sse_event(AnswerComponent(delta=confirm_msg, done=False))
            yield format_sse_event(AnswerComponent(delta="", done=True))
            return

        if tag == "NOT_FOUND" and not is_ticket_regex:
            abstained = True
            yield sse_status("No grounded answer found in your accessible documents")
            yield format_sse_event(
                AbstainNoticeComponent(
                    message="I don't know based on the documents you have access to.",
                    reason="Model determined the retrieved context does not answer this question.",
                    top_score=round(top_score, 4) if top_score is not None else None,
                    threshold=settings.abstention_threshold,
                )
            )
            return

        if is_ticket:
            buffered_ticket_text = "".join(body_parts).strip()
            msg = (
                buffered_ticket_text
                or "Creating a ticket requires your approval — please review the card below."
            )
            if not sent_any_text:
                ttft_ms = (time.perf_counter() - start_ts) * 1000.0
                sent_any_text = True
                yield format_sse_event(AnswerComponent(delta=msg, done=False))
            yield format_sse_event(AnswerComponent(delta="", done=True))
            yield sse_status("Ticket request detected — creating pending approval card…")
            ticket_payload = build_ticket_payload(query, [])
            approval = await propose_create_ticket(
                db,
                user=user,
                payload=ticket_payload,
            )
            yield format_sse_event(
                ApprovalCardComponent(
                    approval_id=str(approval.id),
                    tool_name=approval.tool_name,
                    summary=ticket_payload["title"],
                    idempotency_key=approval.idempotency_key,
                    parameters=ticket_payload,
                    status="PENDING",
                )
            )
            return

        if tag == "CHAT":
            yield format_sse_event(AnswerComponent(delta="", done=True))
            return

        yield format_sse_event(AnswerComponent(delta="", done=True))
        yield sse_status("Verifying inline citations against retrieved sources…")
        full_answer = "".join(body_parts)
        verified_citations, dropped_ids = verify_citations(full_answer, chunks)
        yield format_sse_event(
            CitationListComponent(
                citations=verified_citations,
                dropped_hallucinated_ids=dropped_ids,
            )
        )

        if (
            settings.semantic_cache_enabled
            and full_answer.strip()
            and len(verified_citations) >= 1
            and len(dropped_ids) == 0
        ):
            try:
                await store_semantic_cache(
                    workspace_id=user.workspace_id,
                    roles=user.roles,
                    query=effective_query,
                    query_embedding=query_embedding,
                    answer=full_answer,
                    citations=[c.model_dump() for c in verified_citations],
                )
            except Exception:
                logger.exception("Failed to write semantic cache entry")
    except Exception as exc:
        logger.exception("Error during /query/stream")
        if is_transient_gemini_error(exc):
            yield format_sse_event(
                ErrorComponent(
                    code="rate_limited",
                    message="Demo is temporarily busy or rate-limited — please try again shortly.",
                )
            )
        else:
            yield format_sse_event(
                ErrorComponent(
                    code="query_stream_error",
                    message="An internal error occurred while processing your query.",
                )
            )
    finally:
        total_ms = (time.perf_counter() - start_ts) * 1000.0
        try:
            await record_query_log(
                db,
                workspace_id=user.workspace_id,
                user_id=user.user_id,
                query=query,
                ttft_ms=ttft_ms,
                total_ms=total_ms,
                top_rerank_score=top_score,
                abstained=abstained,
                cache_hit=cache_hit,
                tokens_in=usage.get("tokens_in", 0),
                tokens_out=usage.get("tokens_out", 0),
                model_name=settings.gemini_model,
            )
        except Exception:
            logger.exception("Failed to record query telemetry log")
