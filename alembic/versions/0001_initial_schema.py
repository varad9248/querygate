"""Initial baseline schema (PostgreSQL + pgvector 0.8+, approvals, audit, telemetry).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2027-01-01 00:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto;")
    op.execute("CREATE EXTENSION IF NOT EXISTS vector;")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            email TEXT UNIQUE NOT NULL,
            hashed_password TEXT NOT NULL,
            workspace_id TEXT NOT NULL,
            roles TEXT[] NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS documents (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id TEXT NOT NULL,
            title TEXT NOT NULL,
            source_filename TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            allowed_roles TEXT[] NOT NULL,
            raw_content TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'ready',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_documents_workspace_content_hash UNIQUE (workspace_id, content_hash)
        );
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS document_chunks (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            workspace_id TEXT NOT NULL,
            allowed_roles TEXT[] NOT NULL,
            chunk_index INTEGER NOT NULL,
            content TEXT NOT NULL,
            token_count INTEGER NOT NULL CHECK (token_count > 0 AND token_count <= 400),
            embedding vector(384) NOT NULL,
            search_vector tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_document_chunks_doc_index UNIQUE (document_id, chunk_index)
        );
        """
    )

    op.execute(
        """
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
        """
    )

    op.execute(
        """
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
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id TEXT NOT NULL,
            user_id UUID NOT NULL REFERENCES users(id),
            action TEXT NOT NULL,
            resource_id TEXT NOT NULL,
            metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS query_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id TEXT NOT NULL,
            user_id UUID NOT NULL REFERENCES users(id),
            query TEXT NOT NULL,
            ttft_ms DOUBLE PRECISION NULL,
            total_ms DOUBLE PRECISION NOT NULL,
            top_rerank_score DOUBLE PRECISION NULL,
            abstained BOOLEAN NOT NULL DEFAULT FALSE,
            cache_hit BOOLEAN NOT NULL DEFAULT FALSE,
            tokens_in INTEGER NOT NULL DEFAULT 0,
            tokens_out INTEGER NOT NULL DEFAULT 0,
            estimated_cost_usd NUMERIC(12, 8) NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        """
    )

    op.execute("CREATE INDEX IF NOT EXISTS idx_users_workspace ON users (workspace_id);")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_documents_workspace_hash ON documents (workspace_id, content_hash);"
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_chunks_workspace ON document_chunks (workspace_id);")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_chunks_allowed_roles ON document_chunks USING GIN (allowed_roles);"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_chunks_search_vector ON document_chunks USING GIN (search_vector);"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw ON document_chunks USING hnsw (embedding vector_cosine_ops);"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_approval_requests_workspace_status ON approval_requests (workspace_id, status);"
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_tickets_workspace ON tickets (workspace_id);")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_workspace_created ON audit_logs (workspace_id, created_at DESC);"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_query_logs_workspace_created ON query_logs (workspace_id, created_at DESC);"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS query_logs;")
    op.execute("DROP TABLE IF EXISTS audit_logs;")
    op.execute("DROP TABLE IF EXISTS tickets;")
    op.execute("DROP TABLE IF EXISTS approval_requests;")
    op.execute("DROP TABLE IF EXISTS document_chunks;")
    op.execute("DROP TABLE IF EXISTS documents;")
    op.execute("DROP TABLE IF EXISTS users;")
