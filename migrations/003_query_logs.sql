-- QueryGate Phase 5 Schema: Per-Query Telemetry & Cost Logging

CREATE TABLE IF NOT EXISTS query_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id TEXT NOT NULL,
    user_id UUID NOT NULL REFERENCES users(id),
    query TEXT NOT NULL,
    ttft_ms DOUBLE PRECISION NULL,
    total_ms DOUBLE PRECISION NOT NULL,
    top_rerank_score DOUBLE PRECISION NULL,
    abstained BOOLEAN NOT NULL DEFAULT FALSE,
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd NUMERIC(12, 8) NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_query_logs_workspace_created
    ON query_logs (workspace_id, created_at DESC);
