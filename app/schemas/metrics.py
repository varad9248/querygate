from datetime import datetime
import uuid

from pydantic import BaseModel, ConfigDict


class QueryLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: str
    user_id: uuid.UUID
    query: str
    ttft_ms: float | None = None
    total_ms: float
    top_rerank_score: float | None = None
    abstained: bool
    cache_hit: bool = False
    tokens_in: int
    tokens_out: int
    estimated_cost_usd: float
    created_at: datetime


class QueryMetricsSummary(BaseModel):
    workspace_id: str
    total_queries: int
    abstained_queries: int
    abstention_rate: float
    cache_hits: int = 0
    cache_hit_rate: float = 0.0
    avg_total_ms: float
    p95_total_ms: float
    avg_ttft_ms: float | None = None
    total_tokens_in: int
    total_tokens_out: int
    total_estimated_cost_usd: float
    recent_logs: list[QueryLogOut]
