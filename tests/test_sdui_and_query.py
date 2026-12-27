import json
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from app.core.config import get_settings
from app.llm.citations import verify_citations
from app.llm.router import RouteDecision
from app.retrieval.search import RetrievedChunk
from app.schemas.sdui import (
    AbstainNoticeComponent,
    AnswerComponent,
    ApprovalCardComponent,
    CitationListComponent,
    ErrorComponent,
    format_sse_event,
    validate_sdui_component,
)
from tests.conftest import auth_headers, login_as

ALLOWED_SDUI_TYPES = {"answer", "citation_list", "abstain_notice", "approval_card", "error"}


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


def test_sdui_contract_allows_only_five_versioned_components():
    samples = [
        AnswerComponent(delta="Hello", done=False),
        CitationListComponent(citations=[]),
        AbstainNoticeComponent(
            message="I don't know.",
            reason="Below threshold",
            top_score=-3.0,
            threshold=0.0,
        ),
        ApprovalCardComponent(
            approval_id="apr-1",
            tool_name="create_ticket",
            summary="Open incident ticket",
        ),
        ErrorComponent(code="err", message="Something failed"),
    ]
    for item in samples:
        validated = validate_sdui_component(item)
        assert validated.schema_version == "1.0"
        assert validated.type in ALLOWED_SDUI_TYPES
        frame = format_sse_event(validated)
        assert frame.startswith(f"event: {validated.type}\ndata: ")

    with pytest.raises(ValidationError):
        validate_sdui_component({"schema_version": "1.0", "type": "raw_html", "html": "<script>alert(1)</script>"})


def test_citation_verifier_strips_hallucinated_chunk_ids():
    import uuid

    real_id_1 = uuid.uuid4()
    real_id_2 = uuid.uuid4()
    fake_id = "00000000-fake-hallucinated-9999"

    chunks = [
        RetrievedChunk(
            chunk_id=real_id_1,
            document_id=uuid.uuid4(),
            workspace_id="ws_eng",
            title="Onboarding Guide",
            source_filename="onboarding_guide.md",
            allowed_roles=["public_employee"],
            chunk_index=0,
            content="Hardware security keys (YubiKey 5C) are mandatory for SSO.",
            score=4.2,
        ),
        RetrievedChunk(
            chunk_id=real_id_2,
            document_id=uuid.uuid4(),
            workspace_id="ws_eng",
            title="Git Standards",
            source_filename="git_and_pr_standards.md",
            allowed_roles=["public_employee"],
            chunk_index=0,
            content="Keep PRs under 400 lines whenever possible.",
            score=2.1,
        ),
    ]

    answer = (
        f"Use a YubiKey 5C [{real_id_1}] and keep PRs small [{real_id_2}]. "
        f"Also see [{fake_id}] and [invented_chunk_42]."
    )
    verified, dropped = verify_citations(answer, chunks)

    assert [c.chunk_id for c in verified] == [str(real_id_1), str(real_id_2)]
    assert dropped == [fake_id, "invented_chunk_42"]
    assert all(c.chunk_id in {str(real_id_1), str(real_id_2)} for c in verified)


def test_citation_verifier_handles_single_multiple_and_mixed_comma_lists():
    import uuid

    id1 = uuid.uuid4()
    id2 = uuid.uuid4()
    id3 = uuid.uuid4()
    fake = "deadbeef-0000-0000-0000-000000000000"

    chunks = [
        RetrievedChunk(
            chunk_id=cid,
            document_id=uuid.uuid4(),
            workspace_id="ws_eng",
            title=f"Doc {idx}",
            source_filename=f"doc_{idx}.md",
            allowed_roles=["public_employee"],
            chunk_index=0,
            content=f"Content {idx}",
            score=1.0,
        )
        for idx, cid in enumerate((id1, id2, id3), start=1)
    ]

    # 1. Single ID
    v_single, d_single = verify_citations(f"Fact [{id1}].", chunks)
    assert [c.chunk_id for c in v_single] == [str(id1)]
    assert d_single == []

    # 2. Several valid IDs in one comma-separated bracket
    v_multi, d_multi = verify_citations(f"Fact [{id1}, {id3}].", chunks)
    assert [c.chunk_id for c in v_multi] == [str(id1), str(id3)]
    assert d_multi == []

    # 3. Mix of valid and invalid IDs in one bracket (drops only invalid)
    v_mixed, d_mixed = verify_citations(f"Fact [{id1}, {fake}, {id2}, bad_id_99].", chunks)
    assert [c.chunk_id for c in v_mixed] == [str(id1), str(id2)]
    assert d_mixed == [fake, "bad_id_99"]


@pytest.mark.asyncio
async def test_low_confidence_query_emits_abstain_notice_without_calling_gemini(client):
    login = await login_as(client, "alice.public@querygate.local")
    headers = auth_headers(login["access_token"])

    # Force a high threshold so the gate deterministically abstains
    settings = get_settings()
    q_low = "What is the Wi-Fi password for the Austin office guest network?"
    with patch.object(settings, "abstention_threshold", 99.0), patch(
        "app.api.query.route_query",
        new=AsyncMock(return_value=RouteDecision(intent="knowledge", search_query=q_low, reply="")),
    ), patch(
        "app.api.query.stream_grounded_answer"
    ) as mock_llm:
        resp = await client.post(
            "/query/stream",
            headers=headers,
            json={"query": q_low},
        )
        assert resp.status_code == 200, resp.text
        events = _parse_sse_events(resp.text)
        assert len(events) == 1
        assert events[0]["type"] == "abstain_notice"
        assert events[0]["schema_version"] == "1.0"
        mock_llm.assert_not_called()


@pytest.mark.asyncio
async def test_streaming_endpoint_emits_validated_answer_and_verified_citation_list(client):
    login = await login_as(client, "bob.eng@querygate.local")
    headers = auth_headers(login["access_token"])

    async def _fake_stream(question, chunks):
        real_id = str(chunks[0].chunk_id)
        yield f"Hardware security keys are required [{real_id}]. "
        yield "Ignore fake ref [hallucinated-9999]."

    settings = get_settings()
    q_ans = "What hardware security key is mandatory during onboarding?"
    with patch.object(settings, "abstention_threshold", -99.0), patch(
        "app.api.query.route_query",
        new=AsyncMock(return_value=RouteDecision(intent="knowledge", search_query=q_ans, reply="")),
    ), patch(
        "app.api.query.stream_grounded_answer", side_effect=_fake_stream
    ):
        resp = await client.post(
            "/query/stream",
            headers=headers,
            json={"query": q_ans},
        )
        assert resp.status_code == 200, resp.text
        events = _parse_sse_events(resp.text)
        assert all(ev["schema_version"] == "1.0" for ev in events)
        assert all(ev["type"] in ALLOWED_SDUI_TYPES for ev in events)

        answer_events = [e for e in events if e["type"] == "answer"]
        citation_events = [e for e in events if e["type"] == "citation_list"]
        assert len(answer_events) == 3  # 2 deltas + final done=True frame
        assert answer_events[-1]["done"] is True
        assert len(citation_events) == 1
        cit = citation_events[0]
        assert len(cit["citations"]) == 1
        assert "hallucinated-9999" in cit["dropped_hallucinated_ids"]
        assert not any(c["chunk_id"] == "hallucinated-9999" for c in cit["citations"])
