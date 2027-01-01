from unittest.mock import patch
import uuid

import pytest
from sqlalchemy import text

from app.db.session import AsyncSessionLocal, set_rls_context
from tests.conftest import auth_headers, login_as


@pytest.mark.asyncio
async def test_app_role_cannot_bypass_rls_even_with_bypass_guc_and_context_survives_commit():
    """Verify querygate_app is NOSUPERUSER NOBYPASSRLS, app.bypass_rls has zero effect,
    and after_begin re-applies RLS context across commits."""
    async with AsyncSessionLocal() as session:
        role_info = (
            await session.execute(
                text("SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
            )
        ).one()
        assert role_info.current_user == "querygate_app"
        assert role_info.rolsuper is False
        assert role_info.rolbypassrls is False

        # Even if an app session tries setting app.bypass_rls = 'on', policies ignore it -> 0 rows
        await session.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))
        for table in (
            "documents",
            "document_chunks",
            "approval_requests",
            "tickets",
            "audit_logs",
            "query_logs",
        ):
            count = (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
            assert count == 0, f"Expected 0 rows from {table} with bypass GUC, got {count}"

        await session.rollback()

    # Bind RLS context, commit, and verify context is AUTOMATICALLY re-applied on next transaction
    async with AsyncSessionLocal() as session:
        await set_rls_context(session, workspace_id="ws_eng", roles=["public_employee"])
        before_docs = (
            await session.execute(text("SELECT workspace_id, allowed_roles FROM documents"))
        ).all()
        assert len(before_docs) > 0
        await session.commit()

        after_docs = (
            await session.execute(text("SELECT workspace_id, allowed_roles FROM documents"))
        ).all()
        assert len(after_docs) == len(before_docs)
        for ws, roles in after_docs:
            assert ws == "ws_eng"
            assert "public_employee" in roles


@pytest.mark.asyncio
async def test_api_query_and_approval_lifecycle_succeed_as_querygate_app(client):
    """Real API calls (query, propose, confirm, reject, tickets) work under querygate_app RLS."""
    bob = await login_as(client, "bob.eng@querygate.local")
    headers = auth_headers(bob["access_token"])

    # 1. /query/stream as querygate_app
    async def _fake_stream(
        question, chunks, usage_out=None, *, readable_titles=None, history=None, search_query=None
    ):
        yield f"ANSWER\nGrounded reply [{chunks[0].chunk_id}]."

    with patch("app.services.generation.stream_grounded_answer", side_effect=_fake_stream):
        q_resp = await client.post(
            "/query/stream",
            headers=headers,
            json={"query": f"Rollback command check {uuid.uuid4().hex[:6]}"},
        )
    assert q_resp.status_code == 200, q_resp.text
    assert "Grounded reply" in q_resp.text

    # 2. Approval propose + confirm
    prop1 = await client.post(
        "/approvals/propose",
        headers=headers,
        json={"title": "RLS Confirm Ticket", "description": "Testing RLS confirm", "priority": "high"},
    )
    assert prop1.status_code == 201, prop1.text
    apr1_id = prop1.json()["id"]

    conf1 = await client.post(f"/approvals/{apr1_id}/confirm", headers=headers)
    assert conf1.status_code == 200, conf1.text
    assert conf1.json()["approval"]["status"] == "EXECUTED"

    # 3. Approval propose + reject
    prop2 = await client.post(
        "/approvals/propose",
        headers=headers,
        json={"title": "RLS Reject Ticket", "description": "Testing RLS reject", "priority": "low"},
    )
    assert prop2.status_code == 201, prop2.text
    apr2_id = prop2.json()["id"]

    rej2 = await client.post(f"/approvals/{apr2_id}/reject", headers=headers)
    assert rej2.status_code == 200, rej2.text
    assert rej2.json()["approval"]["status"] == "REJECTED"

    # 4. Cross-workspace user (ws_ops) sees zero ws_eng docs via /documents
    dan = await login_as(client, "dan.public@querygate.local")
    dan_docs = (await client.get("/documents", headers=auth_headers(dan["access_token"]))).json()
    assert len(dan_docs) > 0
    assert all(d["workspace_id"] == "ws_ops" for d in dan_docs)
