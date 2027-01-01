"""Enable PostgreSQL Row-Level Security (RLS) on tenant- and role-scoped tables.

Revision ID: 0002_enable_rls
Revises: 0001_initial_schema
Create Date: 2027-01-01 00:01:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_enable_rls"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ROLE_AND_WORKSPACE_TABLES = ("documents", "document_chunks")
_WORKSPACE_ONLY_TABLES = ("approval_requests", "tickets", "audit_logs", "query_logs")


def upgrade() -> None:
    for table in _ROLE_AND_WORKSPACE_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")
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
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")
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


def downgrade() -> None:
    for table in _ROLE_AND_WORKSPACE_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_tenant_role_isolation ON {table};")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")

    for table in _WORKSPACE_ONLY_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_tenant_isolation ON {table};")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
