from unittest.mock import patch

import pytest

from app.core.config import get_settings
from app.services.queue import get_redis_client
from tests.conftest import auth_headers, login_as


@pytest.mark.asyncio
async def test_non_admin_upload_rejected_with_403(client):
    pub_login = await login_as(client, "alice.public@querygate.local")
    eng_login = await login_as(client, "bob.eng@querygate.local")

    for login in (pub_login, eng_login):
        resp_file = await client.post(
            "/documents/ingest",
            headers=auth_headers(login["access_token"]),
            data={"allowed_roles": "public_employee"},
            files={"file": ("test.md", b"Unauthorized upload test", "text/markdown")},
        )
        assert resp_file.status_code == 403

        resp_text = await client.post(
            "/documents/ingest-text",
            headers=auth_headers(login["access_token"]),
            json={
                "title": "Blocked",
                "source_filename": "blocked.md",
                "content": "Unauthorized text upload test",
                "allowed_roles": ["public_employee"],
            },
        )
        assert resp_text.status_code == 403


@pytest.mark.asyncio
async def test_admin_upload_over_1mb_rejected_with_413(client):
    admin_login = await login_as(client, "carol.admin@querygate.local")
    oversized = b"a" * (1_048_576 + 10)
    resp = await client.post(
        "/documents/ingest",
        headers=auth_headers(admin_login["access_token"]),
        data={"allowed_roles": "admin"},
        files={"file": ("huge.md", oversized, "text/markdown")},
    )
    assert resp.status_code == 413


@pytest.mark.asyncio
async def test_query_stream_rate_limit_enforces_429(client):
    login = await login_as(client, "dan.public@querygate.local")
    headers = auth_headers(login["access_token"])

    # Clear existing rate limit buckets for clean test isolation
    redis_client = get_redis_client()
    try:
        async for key in redis_client.scan_iter("ratelimit:query:*"):
            await redis_client.delete(key)
    finally:
        await redis_client.aclose()

    settings = get_settings()
    with patch.object(settings, "query_rate_limit_per_hour", 2), patch.object(
        settings, "abstention_threshold", 99.0
    ):
        r1 = await client.post("/query/stream", headers=headers, json={"query": "Hi"})
        r2 = await client.post("/query/stream", headers=headers, json={"query": "Hi"})
        r3 = await client.post("/query/stream", headers=headers, json={"query": "Hi"})

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert "Retry-After" in r3.headers

    # Clean up rate limit keys so subsequent tests are unaffected
    redis_client = get_redis_client()
    try:
        async for key in redis_client.scan_iter("ratelimit:query:*"):
            await redis_client.delete(key)
    finally:
        await redis_client.aclose()


@pytest.mark.asyncio
async def test_global_daily_llm_cap_returns_429(client):
    from datetime import datetime, timezone

    login = await login_as(client, "bob.eng@querygate.local")
    headers = auth_headers(login["access_token"])
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    global_key = f"ratelimit:global:gemini:{today}"

    redis_client = get_redis_client()
    try:
        await redis_client.set(global_key, "200", ex=3600)
        settings = get_settings()
        with patch.object(settings, "global_daily_llm_limit", 200):
            resp = await client.post(
                "/query/stream",
                headers=headers,
                json={"query": "What is the rollback command for production querygate-api?"},
            )
        assert resp.status_code == 429
        assert "Retry-After" in resp.headers
        assert "daily" in resp.json()["detail"].lower()
    finally:
        await redis_client.delete(global_key)
        await redis_client.aclose()
