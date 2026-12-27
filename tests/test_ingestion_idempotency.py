import uuid

import pytest
from sqlalchemy import func, select

from app.db.models import Document, DocumentChunk
from app.services.queue import get_job_status
from app.workers.ingestion_worker import run_once
from tests.conftest import auth_headers, login_as


@pytest.mark.asyncio
async def test_reuploading_same_file_creates_zero_duplicates(client, db_session):
    login = await login_as(client, "carol.admin@querygate.local")
    headers = auth_headers(login["access_token"])

    unique_marker = uuid.uuid4().hex
    file_bytes = (
        f"# Idempotency Verification Note {unique_marker}\n\n"
        "Re-uploading this exact markdown file must produce zero duplicate rows "
        "in both documents and document_chunks inside PostgreSQL."
    ).encode("utf-8")

    # First upload -> queued in Redis -> processed by worker
    resp1 = await client.post(
        "/documents/ingest",
        headers=headers,
        data={"title": "Idempotency Test Doc", "allowed_roles": "engineer,admin"},
        files={"file": ("idempotency_test.md", file_bytes, "text/markdown")},
    )
    assert resp1.status_code == 202, resp1.text
    job1 = resp1.json()
    assert await run_once(timeout_seconds=2) is True

    status1 = await get_job_status(job1["job_id"])
    assert status1["status"] == "completed"
    assert status1["deduplicated"] == "false"
    doc_id = uuid.UUID(status1["document_id"])

    doc_count_1 = (
        await db_session.execute(
            select(func.count(Document.id)).where(
                Document.workspace_id == "ws_eng",
                Document.content_hash == job1["content_hash"],
            )
        )
    ).scalar_one()
    chunk_count_1 = (
        await db_session.execute(
            select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == doc_id)
        )
    ).scalar_one()
    assert doc_count_1 == 1
    assert chunk_count_1 >= 1

    # Second upload of the EXACT SAME bytes -> processed by worker -> deduplicated
    resp2 = await client.post(
        "/documents/ingest",
        headers=headers,
        data={"title": "Idempotency Test Doc Duplicate", "allowed_roles": "engineer,admin"},
        files={"file": ("idempotency_test_copy.md", file_bytes, "text/markdown")},
    )
    assert resp2.status_code == 202, resp2.text
    job2 = resp2.json()
    assert job2["content_hash"] == job1["content_hash"]
    assert await run_once(timeout_seconds=2) is True

    status2 = await get_job_status(job2["job_id"])
    assert status2["status"] == "completed"
    assert status2["deduplicated"] == "true"
    assert status2["chunks_created"] == "0"
    assert status2["document_id"] == str(doc_id)

    doc_count_2 = (
        await db_session.execute(
            select(func.count(Document.id)).where(
                Document.workspace_id == "ws_eng",
                Document.content_hash == job1["content_hash"],
            )
        )
    ).scalar_one()
    chunk_count_2 = (
        await db_session.execute(
            select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == doc_id)
        )
    ).scalar_one()
    assert doc_count_2 == 1
    assert chunk_count_2 == chunk_count_1
