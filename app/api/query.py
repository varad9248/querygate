import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timezone
import inspect
import json
import logging
import re
import time

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_trusted_client_ip
from app.api.deps import get_current_user
from app.core.config import get_settings
from app.db.models import Document
from app.db.session import get_db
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
from app.services.queue import get_redis_client
from app.services.semantic_cache import lookup_semantic_cache, store_semantic_cache
from app.services.telemetry import record_query_log

logger = logging.getLogger("querygate.query")

router = APIRouter(prefix="/query", tags=["query"])

VALID_FIRST_LINE_TAGS = {"ANSWER", "CHAT", "NOT_FOUND", "TICKET"}

# Entire normalized message must match a standalone greeting or thanks (never partial substring).
_GREETING_ONLY_RE = re.compile(
    r"^(?:hi|hello|hey|yo|good\s+(?:morning|afternoon|evening)|thanks|thank\s+you|bye|goodbye)$",
    re.IGNORECASE,
)

# Clear first-person questions strictly about the authenticated user's own access/roles/docs.
_MY_ACCESS_RE = re.compile(
    r"^(?:"
    r"what(?:\s+is|'s|\s+are)\s+my\s+(?:access(?:\s*list)?|roles?|permissions?|workspace)"
    r"|my\s+(?:access(?:\s*list)?|roles?|permissions?|workspace|documents|docs|files)"
    r"|which\s+(?:documents|docs|files)\s+can\s+i\s+(?:access|read|see|view)"
    r"|what\s+(?:documents|docs|files)\s+(?:can\s+i\s+(?:access|read|see|view)|do\s+i\s+have\s+access\s+to)"
    r"|what\s+permissions\s+do\s+i\s+have"
    r"|what\s+roles?\s+do\s+i\s+have"
    r"|which\s+workspace\s+am\s+i\s+in"
    r"|show(?:\s+me)?\s+my\s+(?:access(?:\s*list)?|roles?|permissions?|documents|docs|files)"
    r"|list\s+my\s+(?:access(?:\s*list)?|roles?|permissions?|documents|docs|files)"
    r")$",
    re.IGNORECASE,
)


def _normalize_shortcut_text(query: str) -> str:
    """Lowercase, strip surrounding punctuation/whitespace, and collapse internal spaces."""
    cleaned = re.sub(r"[^\w\s']", " ", query.strip().lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _friendly_reply(query: str, workspace_id: str) -> str | None:
    normalized = _normalize_shortcut_text(query)
    if not _GREETING_ONLY_RE.fullmatch(normalized):
        return None
    if normalized.startswith("thank"):
        return "You're welcome! Let me know if you need anything else from your workspace docs."
    if normalized in {"bye", "goodbye"}:
        return "Goodbye! Come back anytime you need help with your runbooks or policies."
    return (
        f"Hi! I'm QueryGate, your assistant for the {workspace_id} workspace. "
        "Ask me anything about your authorized runbooks, policies, or incidents—or ask me to create a ticket "
        "and I'll queue it for your approval."
    )


def _is_my_access_query(query: str) -> bool:
    normalized = _normalize_shortcut_text(query)
    return bool(_MY_ACCESS_RE.fullmatch(normalized))


async def _get_readable_documents(db: AsyncSession, user: CurrentUser) -> list[tuple[str, str]]:
    stmt = (
        select(Document.title, Document.source_filename)
        .where(
            Document.workspace_id == user.workspace_id,
            Document.allowed_roles.overlap(user.roles),
        )
        .order_by(Document.title.asc())
    )
    return [(title, filename) for title, filename in (await db.execute(stmt)).all()]


async def _build_my_access_reply(db: AsyncSession, user: CurrentUser) -> str:
    """Build an exact access summary strictly from verified JWT claims and SQL-filtered documents."""
    rows = await _get_readable_documents(db, user)
    roles_text = ", ".join(sorted(user.roles))
    lines = [
        f"Workspace: {user.workspace_id}",
        f"Roles: {roles_text}",
        f"Accessible documents ({len(rows)}):",
    ]
    for title, filename in rows:
        lines.append(f"- {title} ({filename})")
    return "\n".join(lines)


class QueryStreamRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)
    history: list[ChatHistoryTurn] = Field(default_factory=list, max_length=6)


def _sse_status(step: str) -> str:
    """Out-of-band progress event for the UI's collapsible reasoning steps panel."""
    return f"event: status\ndata: {json.dumps({'step': step})}\n\n"


def _global_daily_llm_key() -> str:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return f"ratelimit:global:gemini:{today}"


async def _enforce_query_rate_limit(user_id: str, client_ip: str, limit_per_hour: int) -> None:
    """Per-(user_id, client_ip) Redis fixed-window limiter so shared demo visitors don't block each other."""
    if limit_per_hour <= 0:
        return
    bucket = int(time.time() // 3600)
    identity_key = f"ratelimit:query:{user_id}:{client_ip}:{bucket}"
    client = get_redis_client()
    try:
        count = await client.incr(identity_key)
        if count == 1:
            await client.expire(identity_key, 3600)
        if count > limit_per_hour:
            ttl = max(1, await client.ttl(identity_key))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Demo is temporarily busy or rate-limited — please try again shortly.",
                headers={"Retry-After": str(ttl)},
            )
    finally:
        await client.aclose()


async def _check_global_daily_llm_limit(limit: int) -> None:
    """Return 429 before invoking Gemini when the global daily spend cap is reached."""
    if limit <= 0:
        return
    key = _global_daily_llm_key()
    client = get_redis_client()
    try:
        raw = await client.get(key)
        if raw is not None and int(raw) >= limit:
            ttl = max(1, await client.ttl(key))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Demo is temporarily busy or daily quota is reached — please try again shortly.",
                headers={"Retry-After": str(ttl)},
            )
    finally:
        await client.aclose()


async def _increment_global_daily_llm_count() -> None:
    key = _global_daily_llm_key()
    client = get_redis_client()
    try:
        count = await client.incr(key)
        if count == 1:
            await client.expire(key, 86400)
    finally:
        await client.aclose()


def _is_transient_gemini_error(exc: Exception) -> bool:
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


def _parse_first_line_tag(first_line: str) -> tuple[str, str]:
    """Return (tag, remainder_if_not_a_tag). Missing/unknown tags default to ANSWER."""
    stripped = first_line.strip()
    upper = stripped.upper()
    if upper in VALID_FIRST_LINE_TAGS:
        return upper, ""
    match = re.match(r"^(ANSWER|CHAT|NOT_FOUND|TICKET)(?:[:\s—-]+(.*))?$", stripped, re.IGNORECASE)
    if match:
        return match.group(1).upper(), (match.group(2) or "").strip()
    return "ANSWER", first_line


def _build_token_stream(
    question: str,
    chunks: list,
    usage: dict[str, int],
    *,
    readable_titles: list[str],
    history: list[ChatHistoryTurn],
    search_query: str,
) -> AsyncIterator[str]:
    target_fn = getattr(stream_grounded_answer, "side_effect", None)
    if not callable(target_fn):
        target_fn = stream_grounded_answer
    sig = inspect.signature(target_fn)
    kwargs = {}
    if "usage_out" in sig.parameters:
        kwargs["usage_out"] = usage
    if "readable_titles" in sig.parameters:
        kwargs["readable_titles"] = readable_titles
    if "history" in sig.parameters:
        kwargs["history"] = history
    if "search_query" in sig.parameters:
        kwargs["search_query"] = search_query
    return stream_grounded_answer(question, chunks, **kwargs)


@router.post("/stream")
async def query_stream(
    request: Request,
    payload: QueryStreamRequest,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    settings = get_settings()
    client_ip = get_trusted_client_ip(request)
    await _enforce_query_rate_limit(user.user_id, client_ip, settings.query_rate_limit_per_hour)
    if _friendly_reply(payload.query, user.workspace_id) is None and not _is_my_access_query(payload.query):
        await _check_global_daily_llm_limit(settings.global_daily_llm_limit)

    async def event_generator() -> AsyncIterator[str]:
        start_ts = time.perf_counter()
        ttft_ms: float | None = None
        top_score: float | None = None
        abstained = False
        cache_hit = False
        usage: dict[str, int] = {"tokens_in": 0, "tokens_out": 0}
        sent_any_text = False

        try:
            greeting = _friendly_reply(payload.query, user.workspace_id)
            if greeting is not None:
                yield _sse_status("Understanding your message…")
                await asyncio.sleep(0.18)
                yield _sse_status(
                    f"Responding directly for workspace {user.workspace_id} (no document lookup needed)"
                )
                await asyncio.sleep(0.18)

                tokens = re.findall(r"\S+\s*|\n", greeting)
                for chunk in tokens:
                    if ttft_ms is None:
                        ttft_ms = (time.perf_counter() - start_ts) * 1000.0
                    sent_any_text = True
                    yield format_sse_event(AnswerComponent(delta=chunk, done=False))
                    await asyncio.sleep(0.025)
                yield format_sse_event(AnswerComponent(delta="", done=True))
                return

            if _is_my_access_query(payload.query):
                yield _sse_status("Reading your verified JWT claims and authorized documents…")
                access_reply = await _build_my_access_reply(db, user)
                ttft_ms = (time.perf_counter() - start_ts) * 1000.0
                sent_any_text = True
                yield format_sse_event(AnswerComponent(delta=access_reply, done=False))
                yield format_sse_event(AnswerComponent(delta="", done=True))
                return

            effective_query = payload.query.strip()
            if payload.history:
                yield _sse_status("Rewriting follow-up question using recent conversation context…")
                await _increment_global_daily_llm_count()
                rewritten = await rewrite_query_with_history(
                    effective_query, payload.history, timeout_seconds=5.0
                )
                if rewritten and rewritten.lower() != effective_query.lower():
                    effective_query = rewritten
                    yield _sse_status(f'Standalone search query: "{effective_query}"')

            is_ticket_regex = detect_create_ticket_intent(payload.query)
            # Offload synchronous ONNX embedding so concurrent /health checks do not stall
            query_embedding = (await asyncio.to_thread(embed_texts, [effective_query]))[0]

            # Role-scoped Redis semantic cache check (never serves across workspaces/roles or ticket intents)
            if not is_ticket_regex and settings.semantic_cache_enabled:
                cached = await lookup_semantic_cache(
                    workspace_id=user.workspace_id,
                    roles=user.roles,
                    query_embedding=query_embedding,
                )
                if cached is not None:
                    cache_hit = True
                    yield _sse_status(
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

            yield _sse_status(
                f"Searching authorized documents in {user.workspace_id} (vector + keyword hybrid)…"
            )
            chunks, _ = await retrieve(
                db,
                query=effective_query,
                workspace_id=user.workspace_id,
                roles=user.roles,
                mode="hybrid_rerank",
                top_k=payload.top_k,
            )
            top_score = float(chunks[0].score) if chunks else None
            readable_titles = [title for title, _ in await _get_readable_documents(db, user)]

            yield _sse_status(
                f"Retrieved {len(chunks)} authorized chunks — generating response with {settings.gemini_model}…"
            )

            # Single generation call with 1 retry on transient 503/429/timeout before any text is sent
            tag = "ANSWER"
            body_parts: list[str] = []

            for attempt in range(2):
                try:
                    await _increment_global_daily_llm_count()
                    token_stream = _build_token_stream(
                        payload.query,
                        chunks,
                        usage,
                        readable_titles=readable_titles,
                        history=payload.history,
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
                            tag, leftover = _parse_first_line_tag(first_line)
                            tag_resolved = True
                            initial_body = f"{leftover}\n{rest}" if leftover else rest
                            if tag != "NOT_FOUND" and initial_body:
                                if ttft_ms is None:
                                    ttft_ms = (time.perf_counter() - start_ts) * 1000.0
                                body_parts.append(initial_body)
                                sent_any_text = True
                                yield format_sse_event(
                                    AnswerComponent(delta=initial_body, done=False)
                                )
                        else:
                            if tag != "NOT_FOUND":
                                if ttft_ms is None:
                                    ttft_ms = (time.perf_counter() - start_ts) * 1000.0
                                body_parts.append(delta)
                                sent_any_text = True
                                yield format_sse_event(AnswerComponent(delta=delta, done=False))

                    # Flush if stream ended without a newline after the first line
                    if not tag_resolved and header_buffer:
                        tag, leftover = _parse_first_line_tag(header_buffer)
                        tag_resolved = True
                        if tag != "NOT_FOUND" and leftover:
                            if ttft_ms is None:
                                ttft_ms = (time.perf_counter() - start_ts) * 1000.0
                            body_parts.append(leftover)
                            sent_any_text = True
                            yield format_sse_event(AnswerComponent(delta=leftover, done=False))

                    break
                except Exception as exc:
                    if not sent_any_text and attempt == 0 and _is_transient_gemini_error(exc):
                        logger.warning("Transient Gemini error on attempt 1; retrying once: %s", type(exc).__name__)
                        await asyncio.sleep(1.0)
                        continue
                    raise

            # Route based on the resolved first-line tag (+ deterministic ticket regex safety net)
            is_ticket = (tag == "TICKET") or is_ticket_regex
            if tag == "NOT_FOUND" and not is_ticket_regex:
                abstained = True
                yield _sse_status("No grounded answer found in your accessible documents")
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
                if not body_parts:
                    msg = "Creating a ticket requires your approval — please review the card below."
                    sent_any_text = True
                    yield format_sse_event(AnswerComponent(delta=msg, done=False))
                    body_parts.append(msg)
                yield format_sse_event(AnswerComponent(delta="", done=True))
                yield _sse_status("Ticket request detected — creating pending approval card…")
                ticket_payload = build_ticket_payload(payload.query, [])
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

            # ANSWER: emit done frame, verify citations, cache only if >=1 verified & 0 dropped
            yield format_sse_event(AnswerComponent(delta="", done=True))
            yield _sse_status("Verifying inline citations against retrieved sources…")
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
            if _is_transient_gemini_error(exc):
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
                    query=payload.query,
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

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
