from collections.abc import AsyncIterator
import logging

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.db.session import get_db
from app.llm.citations import verify_citations
from app.llm.gemini import stream_grounded_answer
from app.retrieval.search import retrieve
from app.schemas.auth import CurrentUser
from app.schemas.sdui import (
    AbstainNoticeComponent,
    AnswerComponent,
    ApprovalCardComponent,
    CitationListComponent,
    ErrorComponent,
    format_sse_event,
)
from app.services.approvals import (
    build_ticket_payload,
    detect_create_ticket_intent,
    propose_create_ticket,
)

logger = logging.getLogger("querygate.query")

router = APIRouter(prefix="/query", tags=["query"])


class QueryStreamRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)


@router.post("/stream")
async def query_stream(
    payload: QueryStreamRequest,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    settings = get_settings()

    async def event_generator() -> AsyncIterator[str]:
        try:
            chunks, _ = await retrieve(
                db,
                query=payload.query,
                workspace_id=user.workspace_id,
                roles=user.roles,
                mode="hybrid_rerank",
                top_k=payload.top_k,
            )

            top_score = float(chunks[0].score) if chunks else None
            if not chunks or top_score is None or top_score < settings.abstention_threshold:
                reason = (
                    "No authorized documents matched the query."
                    if not chunks
                    else f"Top reranker score ({top_score:.4f}) is below abstention threshold ({settings.abstention_threshold:.4f})."
                )
                yield format_sse_event(
                    AbstainNoticeComponent(
                        message="I don't know based on the documents you have access to.",
                        reason=reason,
                        top_score=round(top_score, 4) if top_score is not None else None,
                        threshold=settings.abstention_threshold,
                    )
                )
                return

            full_answer_parts: list[str] = []
            async for delta in stream_grounded_answer(payload.query, chunks):
                full_answer_parts.append(delta)
                yield format_sse_event(AnswerComponent(delta=delta, done=False))

            yield format_sse_event(AnswerComponent(delta="", done=True))

            full_answer = "".join(full_answer_parts)
            verified_citations, dropped_ids = verify_citations(full_answer, chunks)
            yield format_sse_event(
                CitationListComponent(
                    citations=verified_citations,
                    dropped_hallucinated_ids=dropped_ids,
                )
            )

            # Governed action proposal: NEVER execute mutating tools directly
            if detect_create_ticket_intent(payload.query):
                ticket_payload = build_ticket_payload(payload.query, verified_citations)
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
        except Exception as exc:
            logger.exception("Error during /query/stream")
            yield format_sse_event(
                ErrorComponent(
                    code="query_stream_error",
                    message=str(exc),
                )
            )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
