"""Create least-privilege app/worker DB roles and remove app.bypass_rls GUC from policies.

Revision ID: 0003_rls_roles_no_bypass_guc
Revises: 0002_enable_rls
Create Date: 2027-01-01 00:02:00
"""

from collections.abc import Sequence
import os

from alembic import op
from psycopg import sql

revision: str = "0003_rls_roles_no_bypass_guc"
down_revision: str | None = "0002_enable_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ROLE_AND_WORKSPACE_TABLES = ("documents", "document_chunks")
_WORKSPACE_ONLY_TABLES = ("approval_requests", "tickets", "audit_logs", "query_logs")


def _resolve_role_password(env_var: str, dev_default: str) -> str:
    env = os.environ.get("ENV", "development").strip().lower()
    value = os.environ.get(env_var, "").strip()
    if env == "production":
        if not value or value == dev_default or len(value) < 12:
            raise RuntimeError(
                f"SECURITY: {env_var} must be set to a strong password (>= 12 chars) "
                "with no hardcoded default in production."
            )
        return value
    return value or dev_default


def upgrade() -> None:
    app_password = _resolve_role_password("APP_DB_PASSWORD", "querygate_app_pw")
    worker_password = _resolve_role_password("WORKER_DB_PASSWORD", "querygate_worker_pw")

    # Safely quote password literals via psycopg.sql
    bind = op.get_bind()
    driver_conn = bind.connection.driver_connection
    app_pw_sql = sql.Literal(app_password).as_string(driver_conn)
    worker_pw_sql = sql.Literal(worker_password).as_string(driver_conn)

    # 1. Create least-privilege roles idempotently using environment-supplied passwords.
    #    If this migration already ran on a deployed DB, rotate both passwords explicitly with:
    #      ALTER ROLE querygate_app WITH PASSWORD '<new-secret>';
    #      ALTER ROLE querygate_worker WITH PASSWORD '<new-secret>';
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'querygate_app') THEN
                EXECUTE 'CREATE ROLE querygate_app LOGIN PASSWORD ' || quote_literal({app_pw_sql})
                    || ' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS';
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'querygate_worker') THEN
                EXECUTE 'CREATE ROLE querygate_worker LOGIN PASSWORD ' || quote_literal({worker_pw_sql})
                    || ' NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS';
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
