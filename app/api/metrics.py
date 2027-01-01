from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_rls_db
from app.db.models import QueryLog
from app.schemas.auth import CurrentUser
from app.schemas.metrics import QueryLogOut, QueryMetricsSummary

router = APIRouter(prefix="/metrics", tags=["metrics"])


@router.get("/queries", response_model=QueryMetricsSummary)
async def get_query_metrics(
    limit: int = Query(default=25, ge=1, le=200),
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_rls_db),
) -> QueryMetricsSummary:
    agg_stmt = select(
        func.count(QueryLog.id).label("total"),
        func.count(QueryLog.id).filter(QueryLog.abstained.is_(True)).label("abstained"),
        func.count(QueryLog.id).filter(QueryLog.cache_hit.is_(True)).label("cache_hits"),
        func.coalesce(func.avg(QueryLog.total_ms), 0.0).label("avg_total_ms"),
        func.coalesce(
            func.percentile_cont(0.95).within_group(QueryLog.total_ms),
            0.0,
        ).label("p95_total_ms"),
        func.avg(QueryLog.ttft_ms).filter(QueryLog.ttft_ms.is_not(None)).label("avg_ttft_ms"),
        func.coalesce(func.sum(QueryLog.tokens_in), 0).label("tokens_in"),
        func.coalesce(func.sum(QueryLog.tokens_out), 0).label("tokens_out"),
        func.coalesce(func.sum(QueryLog.estimated_cost_usd), 0.0).label("total_cost"),
    ).where(QueryLog.workspace_id == user.workspace_id)

    agg = (await db.execute(agg_stmt)).one()
    total = int(agg.total or 0)
    abstained = int(agg.abstained or 0)
    cache_hits = int(agg.cache_hits or 0)
    avg_total_ms = round(float(agg.avg_total_ms or 0.0), 2) if total else 0.0
    p95_total_ms = round(float(agg.p95_total_ms or 0.0), 2) if total else 0.0
    avg_ttft_ms = round(float(agg.avg_ttft_ms), 2) if agg.avg_ttft_ms is not None else None
    tokens_in = int(agg.tokens_in or 0)
    tokens_out = int(agg.tokens_out or 0)
    total_cost = round(float(agg.total_cost or 0.0), 8)

    is_admin = "admin" in user.roles
    # Non-admin shared demo accounts receive aggregate metrics only (no raw query strings)
    if is_admin:
        recent_rows = (
            await db.execute(
                select(QueryLog)
                .where(QueryLog.workspace_id == user.workspace_id)
                .order_by(QueryLog.created_at.desc())
                .limit(limit)
            )
        ).scalars().all()
        recent_logs = [QueryLogOut.model_validate(r) for r in recent_rows]
    else:
        recent_logs = []

    return QueryMetricsSummary(
        workspace_id=user.workspace_id,
        total_queries=total,
        abstained_queries=abstained,
        abstention_rate=round((abstained / total), 4) if total else 0.0,
        cache_hits=cache_hits,
        cache_hit_rate=round((cache_hits / total), 4) if total else 0.0,
        avg_total_ms=avg_total_ms,
        p95_total_ms=p95_total_ms,
        avg_ttft_ms=avg_ttft_ms,
        total_tokens_in=tokens_in,
        total_tokens_out=tokens_out,
        total_estimated_cost_usd=total_cost,
        recent_logs=recent_logs,
    )
