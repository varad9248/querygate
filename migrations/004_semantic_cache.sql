-- QueryGate Post-Phase-5: Semantic Cache Hit Tracking

ALTER TABLE query_logs
    ADD COLUMN IF NOT EXISTS cache_hit BOOLEAN NOT NULL DEFAULT FALSE;
