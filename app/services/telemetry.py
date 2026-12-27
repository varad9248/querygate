from decimal import Decimal
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import QueryLog

# Gemini Flash-Lite indicative pricing per 1M tokens (USD)
# Kept configurable here for transparent cost estimation.
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-helium": (0.15, 0.60),
    "gemini-2.0-flash-lite": (0.075, 0.30),
}
DEFAULT_PRICING = (0.10, 0.40)


def estimate_cost_usd(model_name: str, tokens_in: int, tokens_out: int) -> Decimal:
    in_rate, out_rate = MODEL_PRICING_PER_1M.get(model_name, DEFAULT_PRICING)
    cost = (tokens_in / 1_000_000.0) * in_rate + (tokens_out / 1_000_000.0) * out_rate
    return Decimal(f"{cost:.8f}")


async def record_query_log(
    session: AsyncSession,
    *,
    workspace_id: str,
    user_id: str,
    query: str,
    ttft_ms: float | None,
    total_ms: float,
    top_rerank_score: float | None,
    abstained: bool,
    tokens_in: int,
    tokens_out: int,
    model_name: str,
    cache_hit: bool = False,
) -> QueryLog:
    row = QueryLog(
        workspace_id=workspace_id,
        user_id=uuid.UUID(user_id),
        query=query,
        ttft_ms=round(ttft_ms, 2) if ttft_ms is not None else None,
        total_ms=round(total_ms, 2),
        top_rerank_score=round(top_rerank_score, 4) if top_rerank_score is not None else None,
        abstained=abstained,
        cache_hit=cache_hit,
        tokens_in=max(0, int(tokens_in)),
        tokens_out=max(0, int(tokens_out)),
        estimated_cost_usd=estimate_cost_usd(model_name, tokens_in, tokens_out),
    )
    session.add(row)
    await session.commit()
    return row
