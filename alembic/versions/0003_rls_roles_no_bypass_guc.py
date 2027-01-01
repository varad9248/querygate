"""Create least-privilege app/worker DB roles and remove app.bypass_rls GUC from policies.

Revision ID: 0003_rls_roles_no_bypass_guc
Revises: 0002_enable_rls
Create Date: 2027-01-01 00:02:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_rls_roles_no_bypass_guc"
down_revision: str | None = "0002_enable_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ROLE_AND_WORKSPACE_TABLES = ("documents", "document_chunks")
_WORKSPACE_ONLY_TABLES = ("approval_requests", "tickets", "audit_logs", "query_logs")


def upgrade() -> None:
    # 1. Create least-privilege roles idempotently (dev defaults only on initial creation;
    #    production deployments should rotate/override passwords via DBA or secrets manager).
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'querygate_app') THEN
                CREATE ROLE querygate_app LOGIN PASSWORD 'querygate_app_pw'
                    NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'querygate_worker') THEN
                CREATE ROLE querygate_worker LOGIN PASSWORD 'querygate_worker_pw'
                    NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS;
            END IF;
        END
        $$;
        """
    )

    op.execute("GRANT USAGE ON SCHEMA public TO querygate_app, querygate_worker;")
    op.execute("GRANT SELECT ON users TO querygate_app;")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON "
        "documents, document_chunks, approval_requests, tickets, audit_logs, query_logs "
        "TO querygate_app;"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON documents, document_chunks TO querygate_worker;"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON users TO querygate_worker;")

    # 2. Rewrite every RLS policy to REMOVE the app.bypass_rls GUC completely.
    for table in _ROLE_AND_WORKSPACE_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_tenant_role_isolation ON {table};")
        op.execute(
            f"""
            CREATE POLICY {table}_tenant_role_isolation ON {table}
            USING (
                workspace_id = current_setting('app.workspace_id', true)
                AND allowed_roles && string_to_array(
                    COALESCE(current_setting('app.user_roles', true), ''),
                    ','
                )
            )
            WITH CHECK (
                workspace_id = current_setting('app.workspace_id', true)
            );
            """
        )

    for table in _WORKSPACE_ONLY_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_tenant_isolation ON {table};")
        op.execute(
            f"""
            CREATE POLICY {table}_tenant_isolation ON {table}
            USING (
                workspace_id = current_setting('app.workspace_id', true)
            )
            WITH CHECK (
                workspace_id = current_setting('app.workspace_id', true)
            );
            """
        )


def downgrade() -> None:
    for table in _ROLE_AND_WORKSPACE_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_tenant_role_isolation ON {table};")
        op.execute(
            f"""
            CREATE POLICY {table}_tenant_role_isolation ON {table}
            USING (
                current_setting('app.bypass_rls', true) = 'on'
                OR (
                    workspace_id = current_setting('app.workspace_id', true)
                    AND allowed_roles && string_to_array(
                        COALESCE(current_setting('app.user_roles', true), ''),
                        ','
                    )
                )
            )
            WITH CHECK (
                current_setting('app.bypass_rls', true) = 'on'
                OR workspace_id = current_setting('app.workspace_id', true)
            );
            """
        )

    for table in _WORKSPACE_ONLY_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_tenant_isolation ON {table};")
        op.execute(
            f"""
            CREATE POLICY {table}_tenant_isolation ON {table}
            USING (
                current_setting('app.bypass_rls', true) = 'on'
                OR workspace_id = current_setting('app.workspace_id', true)
            )
            WITH CHECK (
                current_setting('app.bypass_rls', true) = 'on'
                OR workspace_id = current_setting('app.workspace_id', true)
            );
            """
        )
