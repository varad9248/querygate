from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_trusted_client_ip
from app.api.deps import get_current_user, get_rls_db
from app.core.config import get_settings
from app.llm.rewriter import ChatHistoryTurn
from app.schemas.auth import CurrentUser
from app.services.generation import stream_query_events
from app.services.rate_limit import check_global_daily_llm_limit, enforce_query_rate_limit
from app.services.routing import get_friendly_reply, is_my_access_query

router = APIRouter(prefix="/query", tags=["query"])


class QueryStreamRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)
    history: list[ChatHistoryTurn] = Field(default_factory=list, max_length=6)


@router.post("/stream")
async def query_stream(
    request: Request,
    payload: QueryStreamRequest,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_rls_db),
) -> StreamingResponse:
    settings = get_settings()
    client_ip = get_trusted_client_ip(request)
    await enforce_query_rate_limit(user.user_id, client_ip, settings.query_rate_limit_per_hour)
    if get_friendly_reply(payload.query, user.workspace_id) is None and not is_my_access_query(
        payload.query
    ):
        await check_global_daily_llm_limit(settings.global_daily_llm_limit)

    return StreamingResponse(
        stream_query_events(
            query=payload.query,
            top_k=payload.top_k,
            history=payload.history,
            user=user,
            db=db,
            settings=settings,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
