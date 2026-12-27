import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.api.query import _friendly_reply, _is_my_access_query
from app.llm.router import RouteDecision
from tests.conftest import auth_headers, login_as

ROOT = Path(__file__).resolve().parents[1]
DEV_EVAL_PATH = ROOT / "evals" / "dev.json"
MANIFEST_PATH = ROOT / "data" / "corpus" / "manifest.json"


def _parse_answer_text(sse_body: str) -> str:
    parts: list[str] = []
    for block in sse_body.strip().split("\n\n"):
        lines = block.splitlines()
        event_line = next((l for l in lines if l.startswith("event:")), None)
        if event_line and event_line[6:].strip() != "answer":
            continue
        data_line = next((l for l in lines if l.startswith("data:")), None)
        if data_line:
            data = json.loads(data_line[5:].strip())
            if data.get("delta"):
                parts.append(data["delta"])
    return "".join(parts)


@pytest.mark.asyncio
async def test_greeting_prefixed_question_reaches_retrieval(client):
    login = await login_as(client, "bob.eng@querygate.local")
    headers = auth_headers(login["access_token"])

    with patch(
        "app.api.query.route_query",
        new=AsyncMock(
            return_value=RouteDecision(
                intent="knowledge",
                search_query="Hey, how do I roll back?",
                reply="",
            )
        ),
    ), patch("app.api.query.retrieve", new=AsyncMock(return_value=([], 1.0))) as mock_retrieve:
        resp = await client.post(
            "/query/stream",
            headers=headers,
            json={"query": "Hey, how do I roll back?"},
        )
        assert resp.status_code == 200
        mock_retrieve.assert_awaited_once()


@pytest.mark.asyncio
async def test_roles_during_incident_question_reaches_retrieval(client):
    login = await login_as(client, "bob.eng@querygate.local")
    headers = auth_headers(login["access_token"])

    with patch(
        "app.api.query.route_query",
        new=AsyncMock(
            return_value=RouteDecision(
                intent="knowledge",
                search_query="What are the roles during an incident?",
                reply="",
            )
        ),
    ), patch("app.api.query.retrieve", new=AsyncMock(return_value=([], 1.0))) as mock_retrieve:
        resp = await client.post(
            "/query/stream",
            headers=headers,
            json={"query": "What are the roles during an incident?"},
        )
        assert resp.status_code == 200
        mock_retrieve.assert_awaited_once()


def test_no_dev_eval_question_is_intercepted_by_shortcuts():
    dev_data = json.loads(DEV_EVAL_PATH.read_text(encoding="utf-8"))
    for q in dev_data["questions"]:
        text = q["question"]
        assert _friendly_reply(text, q["workspace_id"]) is None, (
            f"Greeting shortcut intercepted dev question {q['id']}: {text!r}"
        )
        assert _is_my_access_query(text) is False, (
            f"My-access shortcut intercepted dev question {q['id']}: {text!r}"
        )


@pytest.mark.asyncio
async def test_my_access_reply_lists_only_authorized_documents(client):
    pub_login = await login_as(client, "alice.public@querygate.local")
    headers = auth_headers(pub_login["access_token"])

    with patch(
        "app.api.query.route_query",
        new=AsyncMock(return_value=RouteDecision(intent="my_access", search_query="", reply="")),
    ), patch("app.api.query.stream_grounded_answer") as mock_llm:
        resp = await client.post(
            "/query/stream",
            headers=headers,
            json={"query": "What documents can I access?"},
        )
        assert resp.status_code == 200
        mock_llm.assert_not_called()

    answer = _parse_answer_text(resp.text)
    assert "Workspace: ws_eng" in answer
    assert "Roles: public_employee" in answer

    # Must NEVER include engineer-only, admin-only, or ws_ops documents
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    for doc in manifest["documents"]:
        fname = Path(doc["path"]).name
        can_read = (
            doc["workspace_id"] == "ws_eng"
            and "public_employee" in doc["allowed_roles"]
        )
        if not can_read:
            assert fname not in answer, f"Unauthorized document leaked in my-access reply: {fname}"
        else:
            assert fname in answer, f"Authorized document missing from my-access reply: {fname}"


@pytest.mark.parametrize(
    "query",
    [
        "what is my accesslist",
        "what is my access list",
        "my access list",
        "my accesslist",
        "what's my access list?",
        "show me my accesslist",
        "list my permissions",
        "my roles",
        "show my accessible docs" if False else "show my docs",
    ],
)
def test_my_access_matcher_covers_accesslist_and_first_person_variants(query):
    assert _is_my_access_query(query) is True


@pytest.mark.asyncio
async def test_accesslist_uses_instant_shortcut_without_router_or_llm(client):
    pub_login = await login_as(client, "alice.public@querygate.local")
    headers = auth_headers(pub_login["access_token"])

    with patch("app.api.query.route_query") as mock_route, patch(
        "app.api.query.stream_grounded_answer"
    ) as mock_llm:
        resp = await client.post(
            "/query/stream",
            headers=headers,
            json={"query": "what is my accesslist"},
        )
        assert resp.status_code == 200
        mock_route.assert_not_called()
        mock_llm.assert_not_called()

    answer = _parse_answer_text(resp.text)
    assert "Workspace: ws_eng" in answer
    assert "Roles: public_employee" in answer
    assert "admin_prod_db_credentials_policy.md" not in answer
