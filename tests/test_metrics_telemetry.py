from unittest.mock import AsyncMock, patch
import uuid

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import QueryLog
from app.services.telemetry import estimate_cost_usd
from tests.conftest import auth_headers, login_as


def test_estimate_cost_usd_gemini_3_5_flash_lite():
    cost = estimate_cost_usd("gemini-3.5-flash-lite", tokens_in=1_000_000, tokens_out=1_000_000)
    assert float(cost) == pytest.approx(0.50, rel=1e-6)


@pytest.mark.asyncio
async def test_query_logs_persisted_for_answered_and_abstained_and_workspace_isolated(
    client, db_session
):
    eng_login = await login_as(client, "bob.eng@querygate.local")
    ops_login = await login_as(client, "dan.public@querygate.local")
    eng_headers = auth_headers(eng_login["access_token"])
    ops_headers = auth_headers(ops_login["access_token"])

    marker = f"telemetry-check-{uuid.uuid4().hex[:8]}"

    # 1. Abstained query in ws_eng (model returns NOT_FOUND)
    async def _fake_not_found(
        question,
        chunks,
        usage_out=None,
        *,
        readable_titles=None,
        history=None,
        search_query=None,
    ):
        yield "NOT_FOUND\n"

    abstain_q = f"Out of scope question {marker}"
    with patch("app.services.generation.stream_grounded_answer", side_effect=_fake_not_found):
        resp_abstain = await client.post(
            "/query/stream",
            headers=eng_headers,
            json={"query": abstain_q},
        )
        assert resp_abstain.status_code == 200

    # 2. Answered query in ws_eng (mocked Gemini streaming with ANSWER tag + usage_out)
    async def _fake_stream(
        question,
        chunks,
        usage_out=None,
        *,
        readable_titles=None,
        history=None,
        search_query=None,
    ):
        if usage_out is not None:
            usage_out["tokens_in"] = 250
            usage_out["tokens_out"] = 40
        yield f"ANSWER\nAnswer grounded in [{chunks[0].chunk_id}]."

    ans_q = f"Onboarding security key {marker}"
    with patch("app.services.generation.stream_grounded_answer", side_effect=_fake_stream):
        resp_ans = await client.post(
            "/query/stream",
            headers=eng_headers,
            json={"query": ans_q},
        )
        assert resp_ans.status_code == 200

    # Confirm both rows exist in query_logs
    logs = (
        await db_session.execute(
            select(QueryLog).where(QueryLog.query.contains(marker))
        )
    ).scalars().all()
    assert len(logs) == 2

    abstained_row = next(r for r in logs if r.abstained)
    answered_row = next(r for r in logs if not r.abstained)
    assert abstained_row.ttft_ms is None
    assert abstained_row.total_ms > 0
    assert answered_row.ttft_ms is not None and answered_row.ttft_ms > 0
    assert answered_row.tokens_in == 250
    assert answered_row.tokens_out == 40
    assert float(answered_row.estimated_cost_usd) > 0

    # 3. Verify GET /metrics/queries hides raw logs for non-admins and isolates workspaces
    eng_admin_login = await login_as(client, "carol.admin@querygate.local")
    ops_admin_login = await login_as(client, "eve.admin@querygate.local")

    eng_metrics = (await client.get("/metrics/queries", headers=eng_headers)).json()
    eng_admin_metrics = (
        await client.get("/metrics/queries", headers=auth_headers(eng_admin_login["access_token"]))
    ).json()
    ops_metrics = (await client.get("/metrics/queries", headers=ops_headers)).json()
    ops_admin_metrics = (
        await client.get("/metrics/queries", headers=auth_headers(ops_admin_login["access_token"]))
    ).json()

    assert eng_metrics["workspace_id"] == "ws_eng"
    assert eng_metrics["total_queries"] >= 2
    assert eng_metrics["abstained_queries"] >= 1
    assert eng_metrics["avg_total_ms"] > 0
    assert eng_metrics["p95_total_ms"] >= eng_metrics["avg_total_ms"] * 0.5
    assert eng_metrics["avg_ttft_ms"] is not None and eng_metrics["avg_ttft_ms"] > 0
    assert eng_metrics["total_tokens_in"] >= 250
    assert eng_metrics["total_tokens_out"] >= 40
    assert eng_metrics["total_estimated_cost_usd"] > 0
    assert eng_metrics["recent_logs"] == []  # Non-admin receives aggregate metrics only
    assert any(marker in row["query"] for row in eng_admin_metrics["recent_logs"])

    assert ops_metrics["workspace_id"] == "ws_ops"
    assert ops_metrics["recent_logs"] == []
    assert not any(marker in row["query"] for row in ops_admin_metrics["recent_logs"])
