import json
from unittest.mock import AsyncMock, patch
import uuid

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.models import ApprovalRequest, AuditLog, Ticket
from app.llm.router import RouteDecision
from tests.conftest import auth_headers, login_as


def _parse_sse_events(body: str) -> list[dict]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = block.splitlines()
        event_line = next((l for l in lines if l.startswith("event:")), None)
        if event_line and event_line[6:].strip() == "status":
            continue
        data_line = next((l for l in lines if l.startswith("data:")), None)
        if data_line:
            events.append(json.loads(data_line[5:].strip()))
    return events


@pytest.mark.asyncio
async def test_ticket_proposal_creates_pending_approval_with_zero_tickets(client, db_session):
    login = await login_as(client, "bob.eng@querygate.local")
    headers = auth_headers(login["access_token"])

    async def _fake_stream(question, chunks):
        yield f"Rollback uses kubectl rollout undo [{chunks[0].chunk_id}]."

    settings = get_settings()
    ticket_q = "Please create a high priority ticket to review deployment rollback steps"
    with patch.object(settings, "abstention_threshold", -99.0), patch(
        "app.api.query.route_query",
        new=AsyncMock(return_value=RouteDecision(intent="create_ticket", search_query=ticket_q, reply="")),
    ), patch(
        "app.api.query.stream_grounded_answer", side_effect=_fake_stream
    ):
        resp = await client.post(
            "/query/stream",
            headers=headers,
            json={"query": ticket_q},
        )
        assert resp.status_code == 200, resp.text
        events = _parse_sse_events(resp.text)

    approval_cards = [e for e in events if e["type"] == "approval_card"]
    assert len(approval_cards) == 1
    card = approval_cards[0]
    assert card["schema_version"] == "1.0"
    assert card["tool_name"] == "create_ticket"
    assert card["status"] == "PENDING"
    assert card["idempotency_key"]

    approval_id = uuid.UUID(card["approval_id"])
    approval = (
        await db_session.execute(select(ApprovalRequest).where(ApprovalRequest.id == approval_id))
    ).scalar_one()
    assert approval.status == "PENDING"

    ticket_count = (
        await db_session.execute(
            select(func.count(Ticket.id)).where(Ticket.approval_request_id == approval_id)
        )
    ).scalar_one()
    assert ticket_count == 0

    proposed_log = (
        await db_session.execute(
            select(AuditLog).where(
                AuditLog.resource_id == str(approval_id),
                AuditLog.action == "APPROVAL_PROPOSED",
            )
        )
    ).scalar_one_or_none()
    assert proposed_log is not None


@pytest.mark.asyncio
async def test_confirming_approval_twice_creates_exactly_one_ticket(client, db_session):
    eng_login = await login_as(client, "bob.eng@querygate.local")
    headers = auth_headers(eng_login["access_token"])

    propose_resp = await client.post(
        "/approvals/propose",
        headers=headers,
        json={
            "title": "Investigate Redis TTL alert",
            "description": "Redis memory reached 72% warning threshold.",
            "priority": "high",
        },
    )
    assert propose_resp.status_code == 201, propose_resp.text
    approval_data = propose_resp.json()
    approval_id = approval_data["id"]
    idem_key = approval_data["idempotency_key"]

    # First confirm -> creates exactly 1 ticket
    r1 = await client.post(
        f"/approvals/{approval_id}/confirm",
        headers={**headers, "Idempotency-Key": idem_key},
    )
    assert r1.status_code == 200, r1.text
    body1 = r1.json()
    assert body1["approval"]["status"] == "EXECUTED"
    assert body1["idempotent_replay"] is False
    ticket_id = body1["ticket"]["id"]

    # Second confirm -> idempotent replay, ZERO duplicate tickets
    r2 = await client.post(
        f"/approvals/{approval_id}/confirm",
        headers={**headers, "Idempotency-Key": idem_key},
    )
    assert r2.status_code == 200, r2.text
    body2 = r2.json()
    assert body2["approval"]["status"] == "EXECUTED"
    assert body2["idempotent_replay"] is True
    assert body2["ticket"]["id"] == ticket_id

    count = (
        await db_session.execute(
            select(func.count(Ticket.id)).where(
                Ticket.approval_request_id == uuid.UUID(approval_id)
            )
        )
    ).scalar_one()
    assert count == 1

    # Full audit lifecycle recorded
    actions = (
        await db_session.execute(
            select(AuditLog.action).where(
                AuditLog.resource_id.in_([approval_id, ticket_id])
            )
        )
    ).scalars().all()
    assert "APPROVAL_PROPOSED" in actions
    assert "APPROVAL_CONFIRMED" in actions
    assert "TICKET_CREATED" in actions


@pytest.mark.asyncio
async def test_public_employee_and_cross_workspace_denied_on_confirm(client, db_session):
    eng_login = await login_as(client, "bob.eng@querygate.local")
    pub_login = await login_as(client, "alice.public@querygate.local")
    ops_admin_login = await login_as(client, "eve.admin@querygate.local")

    propose_resp = await client.post(
        "/approvals/propose",
        headers=auth_headers(eng_login["access_token"]),
        json={
            "title": "Rotate staging webhook secret",
            "description": "Quarterly secret rotation task.",
            "priority": "medium",
        },
    )
    assert propose_resp.status_code == 201
    approval_id = propose_resp.json()["id"]

    # 1. public_employee denied with 403
    pub_attempt = await client.post(
        f"/approvals/{approval_id}/confirm",
        headers=auth_headers(pub_login["access_token"]),
    )
    assert pub_attempt.status_code == 403

    # 2. Cross-workspace admin (ws_ops) denied with 403
    ops_attempt = await client.post(
        f"/approvals/{approval_id}/confirm",
        headers=auth_headers(ops_admin_login["access_token"]),
    )
    assert ops_attempt.status_code == 403

    ticket_count = (
        await db_session.execute(
            select(func.count(Ticket.id)).where(
                Ticket.approval_request_id == uuid.UUID(approval_id)
            )
        )
    ).scalar_one()
    assert ticket_count == 0

    denied_logs = (
        await db_session.execute(
            select(AuditLog).where(
                AuditLog.resource_id == approval_id,
                AuditLog.action == "APPROVAL_DENIED_RBAC",
            )
        )
    ).scalars().all()
    assert len(denied_logs) == 2


@pytest.mark.asyncio
async def test_rejecting_approval_blocks_subsequent_confirm(client, db_session):
    eng_login = await login_as(client, "bob.eng@querygate.local")
    headers = auth_headers(eng_login["access_token"])

    propose_resp = await client.post(
        "/approvals/propose",
        headers=headers,
        json={
            "title": "Delete unused dashboard",
            "description": "Proposed cleanup ticket.",
            "priority": "low",
        },
    )
    assert propose_resp.status_code == 201
    approval_id = propose_resp.json()["id"]

    rej = await client.post(f"/approvals/{approval_id}/reject", headers=headers)
    assert rej.status_code == 200
    assert rej.json()["approval"]["status"] == "REJECTED"
    assert rej.json()["ticket"] is None

    # Subsequent confirm must be blocked with 409
    confirm_after_reject = await client.post(
        f"/approvals/{approval_id}/confirm", headers=headers
    )
    assert confirm_after_reject.status_code == 409

    ticket_count = (
        await db_session.execute(
            select(func.count(Ticket.id)).where(
                Ticket.approval_request_id == uuid.UUID(approval_id)
            )
        )
    ).scalar_one()
    assert ticket_count == 0
