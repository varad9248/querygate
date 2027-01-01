import json
from unittest.mock import AsyncMock, patch
import uuid

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import QueryLog
from app.services.embeddings import embed_texts
from app.services.ingestion import ingest_document
from app.services.semantic_cache import (
    invalidate_workspace_cache,
    lookup_semantic_cache,
    store_semantic_cache,
)
from tests.conftest import auth_headers, login_as


def _parse_sse_events(body: str) -> list[dict]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = block.splitlines()
        event_line = next((l for l in lines if l.startswith("event:")), None)
        data_line = next((l for l in lines if l.startswith("data:")), None)
        if data_line:
            ev = json.loads(data_line[5:].strip())
            if event_line:
                ev["_event"] = event_line[6:].strip()
            events.append(ev)
    return events


@pytest.mark.asyncio
async def test_zero_cross_role_semantic_cache_leakage(client):
    await invalidate_workspace_cache("ws_eng")
    marker = uuid.uuid4().hex[:8]
    secret_question = f"What is the Vault breakglass secret path {marker}?"
    secret_answer = f"ADMIN_ONLY_SECRET_PATH_{marker}"
    qvec = embed_texts([secret_question])[0]

    # Seed cache strictly under admin role bucket
    await store_semantic_cache(
        workspace_id="ws_eng",
        roles=["public_employee", "engineer", "admin"],
        query=secret_question,
        query_embedding=qvec,
        answer=secret_answer,
        citations=[],
    )

    # Query exact same question as public_employee -> MUST be a cache miss
    pub_hit = await lookup_semantic_cache(
        workspace_id="ws_eng",
        roles=["public_employee"],
        query_embedding=qvec,
    )
    assert pub_hit is None

    # Also verify via /query/stream API endpoint: public_employee never receives admin cached answer
    pub_login = await login_as(client, "alice.public@querygate.local")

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

    with patch("app.services.generation.stream_grounded_answer", side_effect=_fake_not_found):
        resp = await client.post(
            "/query/stream",
            headers=auth_headers(pub_login["access_token"]),
            json={"query": secret_question},
        )
        assert resp.status_code == 200
        assert secret_answer not in resp.text

    await invalidate_workspace_cache("ws_eng")


@pytest.mark.asyncio
async def test_semantic_cache_hit_and_invalidation_on_new_document(client, db_session):
    await invalidate_workspace_cache("ws_eng")
    eng_login = await login_as(client, "bob.eng@querygate.local")
    headers = auth_headers(eng_login["access_token"])
    marker = uuid.uuid4().hex[:8]
    q = f"What is the rollback command for production querygate-api {marker}?"

    async def _fake_stream(
        question,
        chunks,
        usage_out=None,
        *,
        readable_titles=None,
        history=None,
        search_query=None,
    ):
        yield f"ANSWER\nRun kubectl rollout undo deployment/querygate-api -n prod [{chunks[0].chunk_id}]."

    with patch("app.services.generation.stream_grounded_answer", side_effect=_fake_stream) as mock_llm:
        # 1. Cold miss -> calls Gemini and populates cache
        r1 = await client.post("/query/stream", headers=headers, json={"query": q})
        assert r1.status_code == 200
        assert mock_llm.call_count == 1

        # 2. Repeat query -> cache hit, skips Gemini completely!
        r2 = await client.post("/query/stream", headers=headers, json={"query": q})
        assert r2.status_code == 200
        assert mock_llm.call_count == 1  # NOT called again!

    # Confirm second query logged cache_hit=True
    logs = (
        await db_session.execute(
            select(QueryLog)
            .where(QueryLog.query == q)
            .order_by(QueryLog.created_at.asc())
        )
    ).scalars().all()
    assert len(logs) == 2
    assert logs[0].cache_hit is False
    assert logs[1].cache_hit is True

    # 3. Ingesting a new document into ws_eng invalidates its semantic cache
    await ingest_document(
        db_session,
        workspace_id="ws_eng",
        title=f"Cache Invalidation Doc {marker}",
        source_filename=f"invalidate_{marker}.md",
        content=f"Updated deployment rollback procedure note {marker}.",
        allowed_roles=["engineer", "admin"],
    )
    after_ingest = await lookup_semantic_cache(
        workspace_id="ws_eng",
        roles=["public_employee", "engineer"],
        query_embedding=embed_texts([q])[0],
    )
    assert after_ingest is None


@pytest.mark.asyncio
async def test_multiturn_followup_rewrites_query_before_retrieval(client):
    await invalidate_workspace_cache("ws_eng")
    eng_login = await login_as(client, "bob.eng@querygate.local")
    headers = auth_headers(eng_login["access_token"])

    rewritten_q = "What is the API rate limit for authenticated public_employee tokens?"
    captured_queries: list[str] = []

    async def _fake_retrieve(
        db, *, query, workspace_id, roles, mode, top_k, query_embedding=None, enable_reranker=None
    ):
        captured_queries.append(query)
        return [], 1.0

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

    with patch(
        "app.services.generation.rewrite_query_with_history",
        new=AsyncMock(return_value=rewritten_q),
    ) as mock_rewrite, patch(
        "app.services.generation.retrieve",
        side_effect=_fake_retrieve,
    ), patch(
        "app.services.generation.stream_grounded_answer",
        side_effect=_fake_not_found,
    ):
        resp = await client.post(
            "/query/stream",
            headers=headers,
            json={
                "query": "What about for public employees?",
                "history": [
                    {"role": "user", "content": "What is the API rate limit for engineers?"},
                    {"role": "assistant", "content": "Engineers get 120 requests per minute."},
                ],
            },
        )
        assert resp.status_code == 200
        events = _parse_sse_events(resp.text)

    mock_rewrite.assert_awaited_once()
    assert captured_queries == [rewritten_q]
    status_steps = [e.get("step", "") for e in events if e.get("_event") == "status"]
    assert any(rewritten_q in step for step in status_steps)


@pytest.mark.asyncio
async def test_ticket_intent_bypasses_semantic_cache_lookup_and_write(client):
    await invalidate_workspace_cache("ws_eng")
    eng_login = await login_as(client, "bob.eng@querygate.local")
    headers = auth_headers(eng_login["access_token"])
    marker = uuid.uuid4().hex[:8]
    ticket_q = f"Please create a high priority ticket to review deployment rollback {marker}"

    async def _fake_stream(
        question,
        chunks,
        usage_out=None,
        *,
        readable_titles=None,
        history=None,
        search_query=None,
    ):
        yield "TICKET\nCreating a ticket requires your approval."

    with patch("app.services.generation.stream_grounded_answer", side_effect=_fake_stream), patch(
        "app.services.generation.lookup_semantic_cache", new=AsyncMock(return_value=None)
    ) as mock_lookup, patch(
        "app.services.generation.store_semantic_cache", new=AsyncMock()
    ) as mock_store:
        resp = await client.post("/query/stream", headers=headers, json={"query": ticket_q})
        assert resp.status_code == 200
        events = _parse_sse_events(resp.text)

    assert any(e.get("type") == "approval_card" for e in events)
    mock_lookup.assert_not_awaited()
    mock_store.assert_not_awaited()


@pytest.mark.asyncio
async def test_semantic_cache_lookup_uses_rewritten_standalone_query(client):
    await invalidate_workspace_cache("ws_eng")
    eng_login = await login_as(client, "bob.eng@querygate.local")
    headers = auth_headers(eng_login["access_token"])

    rewritten_q = "What are the API Gateway rate limits for public_employee tokens?"
    captured_embed_inputs: list[str] = []

    def _spy_embed(texts):
        captured_embed_inputs.extend(texts)
        return embed_texts(texts)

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

    with patch(
        "app.services.generation.rewrite_query_with_history",
        new=AsyncMock(return_value=rewritten_q),
    ), patch(
        "app.services.generation.embed_texts",
        side_effect=_spy_embed,
    ), patch(
        "app.services.generation.retrieve",
        new=AsyncMock(return_value=([], 1.0)),
    ), patch(
        "app.services.generation.stream_grounded_answer",
        side_effect=_fake_not_found,
    ):
        resp = await client.post(
            "/query/stream",
            headers=headers,
            json={
                "query": "What about its limits?",
                "history": [
                    {"role": "user", "content": "Tell me about the API Gateway."},
                    {"role": "assistant", "content": "It enforces rate limits per role."},
                ],
            },
        )
        assert resp.status_code == 200

    assert captured_embed_inputs[0] == rewritten_q


@pytest.mark.asyncio
async def test_chat_tag_emits_answer_without_citation_list_or_cache(client):
    pub_login = await login_as(client, "alice.public@querygate.local")
    headers = auth_headers(pub_login["access_token"])

    async def _fake_chat(
        question,
        chunks,
        usage_out=None,
        *,
        readable_titles=None,
        history=None,
        search_query=None,
    ):
        yield "CHAT\nI help with handbook topics in your workspace."

    with patch("app.services.generation.stream_grounded_answer", side_effect=_fake_chat), patch(
        "app.services.generation.store_semantic_cache", new=AsyncMock()
    ) as mock_store:
        resp_chat = await client.post(
            "/query/stream",
            headers=headers,
            json={"query": "What is the capital of Mars?"},
        )
        assert resp_chat.status_code == 200
        events = _parse_sse_events(resp_chat.text)
        assert any(e.get("type") == "answer" for e in events)
        assert not any(e.get("type") == "citation_list" for e in events)
        assert "I help with handbook topics in your workspace." in resp_chat.text
        mock_store.assert_not_awaited()

    # my_access shortcut queries PostgreSQL strictly using JWT claims (never LLM)
    with patch("app.services.generation.stream_grounded_answer") as mock_ans:
        resp_acc = await client.post(
            "/query/stream",
            headers=headers,
            json={"query": "what is my accesslist"},
        )
        assert resp_acc.status_code == 200
        mock_ans.assert_not_called()
        assert "Workspace: ws_eng" in resp_acc.text
        assert "Roles: public_employee" in resp_acc.text
        assert "admin_prod_db_credentials_policy.md" not in resp_acc.text

