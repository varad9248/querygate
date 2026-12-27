import math

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.models import QueryLog
from app.db.session import get_db
from app.schemas.auth import CurrentUser
from app.schemas.metrics import QueryLogOut, QueryMetricsSummary

router = APIRouter(prefix="/metrics", tags=["metrics"])


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((p / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


@router.get("/queries", response_model=QueryMetricsSummary)
async def get_query_metrics(
    limit: int = Query(default=25, ge=1, le=200),
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> QueryMetricsSummary:
    rows = (
        await db.execute(
            select(QueryLog)
            .where(QueryLog.workspace_id == user.workspace_id)
            .order_by(QueryLog.created_at.desc())
        )
    ).scalars().all()

    total = len(rows)
    abstained = sum(1 for r in rows if r.abstained)
    cache_hits = sum(1 for r in rows if getattr(r, "cache_hit", False))
    total_ms_values = [float(r.total_ms) for r in rows]
    ttft_values = [float(r.ttft_ms) for r in rows if r.ttft_ms is not None]
    tokens_in = sum(int(r.tokens_in) for r in rows)
    tokens_out = sum(int(r.tokens_out) for r in rows)
    total_cost = sum(float(r.estimated_cost_usd) for r in rows)

    is_admin = "admin" in user.roles
    # Non-admin shared demo accounts receive aggregate metrics only (no raw query strings)
    recent_logs = (
        [QueryLogOut.model_validate(r) for r in rows[:limit]] if is_admin else []
    )

    return QueryMetricsSummary(
        workspace_id=user.workspace_id,
        total_queries=total,
        abstained_queries=abstained,
        abstention_rate=round((abstained / total), 4) if total else 0.0,
        cache_hits=cache_hits,
        cache_hit_rate=round((cache_hits / total), 4) if total else 0.0,
        avg_total_ms=round(sum(total_ms_values) / total, 2) if total else 0.0,
        p95_total_ms=_percentile(total_ms_values, 95.0),
        avg_ttft_ms=round(sum(ttft_values) / len(ttft_values), 2) if ttft_values else None,
        total_tokens_in=tokens_in,
        total_tokens_out=tokens_out,
        total_estimated_cost_usd=round(total_cost, 8),
        recent_logs=recent_logs,
    )
