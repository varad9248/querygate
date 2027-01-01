import uuid

import pytest
from fastapi import Depends
from sqlalchemy import text

from app.api.deps import get_current_user, get_rls_db
from app.db.session import AsyncSessionLocal, set_rls_context
from app.main import app
from app.schemas.auth import CurrentUser
from tests.conftest import auth_headers, login_as


@pytest.mark.asyncio
async def test_rls_enforces_workspace_and_role_isolation_without_where_clause():
    """Under a non-superuser role, raw SELECTs with NO WHERE clause return 0 unauthorized rows."""
    test_role = f"qg_rls_probe_{uuid.uuid4().hex[:8]}"
    async with AsyncSessionLocal() as session:
        try:
            await session.execute(text(f"CREATE ROLE {test_role} NOLOGIN NOSUPERUSER NOBYPASSRLS"))
            await session.execute(
                text(
                    f"GRANT SELECT ON documents, document_chunks, approval_requests, "
                    f"tickets, audit_logs, query_logs TO {test_role}"
                )
            )
            await session.execute(text(f"SET LOCAL ROLE {test_role}"))

            # 1. No session context set -> 0 rows visible across every RLS-protected table
            for table in (
                "documents",
                "document_chunks",
                "approval_requests",
                "tickets",
                "audit_logs",
                "query_logs",
            ):
                count = (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
                assert count == 0, f"Expected 0 rows from {table} without RLS context, got {count}"

            # 2. Scoped to ws_eng + public_employee -> NO admin-only or ws_ops rows returned
            await set_rls_context(session, workspace_id="ws_eng", roles=["public_employee"])

            docs = (
                await session.execute(text("SELECT workspace_id, allowed_roles FROM documents"))
            ).all()
            assert len(docs) > 0
            for ws, roles in docs:
                assert ws == "ws_eng"
                assert "public_employee" in roles

            chunks = (
                await session.execute(
                    text("SELECT workspace_id, allowed_roles FROM document_chunks")
                )
            ).all()
            assert len(chunks) > 0
            for ws, roles in chunks:
                assert ws == "ws_eng"
                assert "public_employee" in roles

            await session.execute(text("RESET ROLE"))
        finally:
            await session.rollback()


@pytest.mark.asyncio
async def test_fastapi_endpoints_work_end_to_end_under_non_superuser_rls_role(client):
    """Real FastAPI requests under a NOSUPERUSER NOBYPASSRLS role succeed and never leak data."""
    app_role = f"qg_api_rls_{uuid.uuid4().hex[:8]}"
    async with AsyncSessionLocal() as setup_session:
        await setup_session.execute(
            text(f"CREATE ROLE {app_role} NOLOGIN NOSUPERUSER NOBYPASSRLS")
        )
        await setup_session.execute(
            text(
                f"GRANT SELECT, INSERT, UPDATE ON documents, document_chunks, "
                f"approval_requests, tickets, audit_logs, query_logs TO {app_role}"
            )
        )
        await setup_session.execute(text(f"GRANT SELECT ON users TO {app_role}"))
        await setup_session.commit()

    async def _non_superuser_rls_db(user: CurrentUser = Depends(get_current_user)):
        async with AsyncSessionLocal() as session:
            try:
                await session.execute(text(f"SET LOCAL ROLE {app_role}"))
                await set_rls_context(session, workspace_id=user.workspace_id, roles=user.roles)
                yield session
            finally:
                await session.rollback()

    app.dependency_overrides[get_rls_db] = _non_superuser_rls_db
    try:
        alice = await login_as(client, "alice.public@querygate.local")
        alice_headers = auth_headers(alice["access_token"])

        docs_resp = await client.get("/documents", headers=alice_headers)
        assert docs_resp.status_code == 200, docs_resp.text
        docs = docs_resp.json()
        assert len(docs) > 0
        for doc in docs:
            assert doc["workspace_id"] == "ws_eng"
            assert "public_employee" in doc["allowed_roles"]

        search_resp = await client.post(
            "/retrieval/search",
            headers=alice_headers,
            json={
                "query": "admin break-glass database credentials policy",
                "mode": "hybrid",
                "top_k": 5,
            },
        )
        assert search_resp.status_code == 200, search_resp.text
        results = search_resp.json()["results"]
        for item in results:
            assert item["workspace_id"] == "ws_eng"
            assert "public_employee" in item["allowed_roles"]

        metrics_resp = await client.get("/metrics/queries", headers=alice_headers)
        assert metrics_resp.status_code == 200, metrics_resp.text
        assert metrics_resp.json()["workspace_id"] == "ws_eng"

        dan = await login_as(client, "dan.public@querygate.local")
        dan_docs_resp = await client.get("/documents", headers=auth_headers(dan["access_token"]))
        assert dan_docs_resp.status_code == 200, dan_docs_resp.text
        dan_docs = dan_docs_resp.json()
        assert len(dan_docs) > 0
        for doc in dan_docs:
            assert doc["workspace_id"] == "ws_ops"
            assert "public_employee" in doc["allowed_roles"]
    finally:
        app.dependency_overrides.pop(get_rls_db, None)
        async with AsyncSessionLocal() as cleanup:
            await cleanup.execute(
                text(
                    f"REVOKE ALL PRIVILEGES ON documents, document_chunks, approval_requests, "
                    f"tickets, audit_logs, query_logs, users FROM {app_role}"
                )
            )
            await cleanup.execute(text(f"DROP ROLE IF EXISTS {app_role}"))
            await cleanup.commit()
