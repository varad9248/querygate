from unittest.mock import patch
import uuid

import pytest

from app.core.config import Settings, get_settings
from app.services.queue import get_redis_client, push_ingest_job
from tests.conftest import auth_headers, login_as


def test_production_config_rejects_weak_jwt_secret_and_wildcard_cors():
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        Settings(env="production", jwt_secret="dev-insecure-secret-change-in-production-32chars").validate_production()

    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        Settings(
            env="production",
            jwt_secret="x" * 40,
            cors_origins="*",
        ).validate_production()

    # Valid explicit production config passes
    Settings(
        env="production",
        jwt_secret="a" * 48,
        cors_origins="https://querygate.vercel.app",
    ).validate_production()


@pytest.mark.asyncio
async def test_unauthenticated_access_returns_401_on_every_protected_endpoint(client):
    fake_uuid = "00000000-0000-0000-0000-000000000001"
    checks = [
        client.get("/metrics/queries"),
        client.get("/tickets"),
        client.get("/audit-logs"),
        client.get("/documents"),
        client.get("/documents/jobs/some-job-id"),
        client.post(
            "/documents/ingest",
            data={"allowed_roles": "admin"},
            files={"file": ("a.md", b"hello", "text/markdown")},
        ),
        client.post(f"/approvals/{fake_uuid}/confirm"),
        client.post(f"/approvals/{fake_uuid}/reject"),
        client.post("/retrieval/search", json={"query": "hello"}),
        client.post("/query/stream", json={"query": "hello"}),
    ]
    for coro in checks:
        resp = await coro
        assert resp.status_code == 401, f"Expected 401, got {resp.status_code} for {resp.request.url}"


@pytest.mark.asyncio
async def test_cross_workspace_isolation_across_all_protected_endpoints(client):
    eng_admin = await login_as(client, "carol.admin@querygate.local")
    ops_admin = await login_as(client, "eve.admin@querygate.local")
    eng_headers = auth_headers(eng_admin["access_token"])
    ops_headers = auth_headers(ops_admin["access_token"])

    # 1. Create a ws_eng ingestion job and verify ws_ops cannot inspect it
    job_id = str(uuid.uuid4())
    await push_ingest_job(
        job_id,
        {
            "workspace_id": "ws_eng",
            "title": "Audit Isolation Doc",
            "source_filename": "audit.md",
            "content": "ws_eng private job",
            "allowed_roles": ["admin"],
            "content_hash": uuid.uuid4().hex,
        },
    )
    cross_job = await client.get(f"/documents/jobs/{job_id}", headers=ops_headers)
    assert cross_job.status_code == 403
    # Read & ack the synthetic test job so it does not pollute subsequent worker tests
    from app.services.queue import ack_ingest_job, read_ingest_jobs

    entries = await read_ingest_jobs(consumer_name="test-cleanup", count=5, block_ms=100)
    for entry in entries:
        await ack_ingest_job(entry.message_id)

    # 2. Propose & confirm a ws_eng approval; verify ws_ops cannot confirm or see ticket/audit
    marker = uuid.uuid4().hex[:8]
    prop = await client.post(
        "/approvals/propose",
        headers=eng_headers,
        json={
            "title": f"Eng Secret Ticket {marker}",
            "description": "Internal ws_eng ticket",
            "priority": "high",
        },
    )
    assert prop.status_code == 201
    approval_id = prop.json()["id"]

    cross_confirm = await client.post(f"/approvals/{approval_id}/confirm", headers=ops_headers)
    # Under PostgreSQL RLS, cross-workspace approval is hidden (404) rather than leaking existence
    assert cross_confirm.status_code in (403, 404)

    # Confirm legitimately as ws_eng admin
    ok_confirm = await client.post(f"/approvals/{approval_id}/confirm", headers=eng_headers)
    assert ok_confirm.status_code == 200

    # Verify ws_ops sees zero ws_eng tickets, audit logs, or metrics
    ops_tickets = (await client.get("/tickets", headers=ops_headers)).json()
    assert not any(marker in t["title"] for t in ops_tickets)

    ops_audit = (await client.get("/audit-logs", headers=ops_headers)).json()
    assert not any(a["resource_id"] == approval_id and a["action"] == "APPROVAL_CONFIRMED" for a in ops_audit)

    ops_metrics = (await client.get("/metrics/queries", headers=ops_headers)).json()
    assert ops_metrics["workspace_id"] == "ws_ops"
    assert all(row["workspace_id"] == "ws_ops" for row in ops_metrics["recent_logs"])


@pytest.mark.asyncio
async def test_oversized_inputs_rejected(client):
    login = await login_as(client, "bob.eng@querygate.local")
    headers = auth_headers(login["access_token"])

    # Query > 1000 chars rejected with 422
    r_query = await client.post(
        "/query/stream",
        headers=headers,
        json={"query": "x" * 1001},
    )
    assert r_query.status_code == 422

    # History > 6 turns rejected with 422
    r_hist = await client.post(
        "/query/stream",
        headers=headers,
        json={
            "query": "Follow-up?",
            "history": [{"role": "user", "content": "hi"}] * 7,
        },
    )
    assert r_hist.status_code == 422

    # Request body > 2 MB rejected with 413
    r_body = await client.post(
        "/query/stream",
        headers={**headers, "Content-Type": "application/json"},
        content=b'{"query":"' + b"a" * 2_200_000 + b'"}',
    )
    assert r_body.status_code == 413


@pytest.mark.asyncio
async def test_login_rate_limiting_counts_only_failures_and_scopes_by_ip_and_email(client):
    email = "bob.eng@querygate.local"
    redis_client = get_redis_client()
    try:
        async for key in redis_client.scan_iter("ratelimit:login:*"):
            await redis_client.delete(key)
    finally:
        await redis_client.aclose()

    settings = get_settings()
    with patch.object(settings, "login_rate_limit_per_15m", 3):
        # 1. 20 consecutive SUCCESSFUL logins to the same demo account MUST all return 200
        for _ in range(20):
            ok = await client.post(
                "/auth/login",
                headers={"X-Forwarded-For": "203.0.113.10"},
                json={"email": email, "password": "password123"},
            )
            assert ok.status_code == 200

        # 2. Repeated FAILED logins from one (IP, email) trigger 429
        r1 = await client.post(
            "/auth/login",
            headers={"X-Forwarded-For": "203.0.113.10"},
            json={"email": email, "password": "wrong"},
        )
        r2 = await client.post(
            "/auth/login",
            headers={"X-Forwarded-For": "203.0.113.10"},
            json={"email": email, "password": "wrong"},
        )
        r3 = await client.post(
            "/auth/login",
            headers={"X-Forwarded-For": "203.0.113.10"},
            json={"email": email, "password": "wrong"},
        )
        r4 = await client.post(
            "/auth/login",
            headers={"X-Forwarded-For": "203.0.113.10"},
            json={"email": email, "password": "wrong"},
        )
        assert (r1.status_code, r2.status_code, r3.status_code, r4.status_code) == (401, 401, 401, 429)
        assert "Retry-After" in r4.headers

        # 3. Different IP using the same demo email is NOT locked out
        other_ip_ok = await client.post(
            "/auth/login",
            headers={"X-Forwarded-For": "198.51.100.77"},
            json={"email": email, "password": "password123"},
        )
        assert other_ip_ok.status_code == 200

    redis_client = get_redis_client()
    try:
        async for key in redis_client.scan_iter("ratelimit:login:*"):
            await redis_client.delete(key)
    finally:
        await redis_client.aclose()
