-- QueryGate Phase 4 Schema: Governed Approvals, Tickets, and Audit Logs

CREATE TABLE IF NOT EXISTS approval_requests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id TEXT NOT NULL,
    requested_by_user_id UUID NOT NULL REFERENCES users(id),
    tool_name TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'EXECUTED', 'FAILED')),
    idempotency_key TEXT NOT NULL,
    decided_by_user_id UUID NULL REFERENCES users(id),
    decided_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_approval_requests_idempotency_key UNIQUE (idempotency_key)
);

CREATE TABLE IF NOT EXISTS tickets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id TEXT NOT NULL,
    approval_request_id UUID NOT NULL REFERENCES approval_requests(id),
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'medium'
        CHECK (priority IN ('low', 'medium', 'high', 'critical')),
    created_by_user_id UUID NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_tickets_approval_request_id UNIQUE (approval_request_id)
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id TEXT NOT NULL,
    user_id UUID NOT NULL REFERENCES users(id),
    action TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_approval_requests_workspace_status
    ON approval_requests (workspace_id, status);

CREATE INDEX IF NOT EXISTS idx_tickets_workspace
    ON tickets (workspace_id);

CREATE INDEX IF NOT EXISTS idx_audit_logs_workspace_created
    ON audit_logs (workspace_id, created_at DESC);
