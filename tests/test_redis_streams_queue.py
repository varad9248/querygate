import asyncio
from unittest.mock import AsyncMock, patch
import uuid

import pytest

from app.core.config import get_settings
from app.services.queue import (
    INGEST_CONSUMER_GROUP,
    ack_ingest_job,
    claim_stale_ingest_jobs,
    get_job_status,
    get_pending_delivery_count,
    get_redis_client,
    push_ingest_job,
    read_ingest_jobs,
)
from app.workers.ingestion_worker import _handle_stream_job


@pytest.mark.asyncio
async def test_redis_stream_ack_and_crash_recovery_via_xautoclaim():
    settings = get_settings()
    r = get_redis_client()
    try:
        await r.delete(settings.ingest_queue_key)
    finally:
        await r.aclose()

    job_id = f"stream-ack-{uuid.uuid4().hex[:8]}"
    msg_id = await push_ingest_job(
        job_id,
        {
            "workspace_id": "ws_eng",
            "title": "Stream Test Doc",
            "source_filename": "stream.md",
            "content": "hello redis streams",
            "content_hash": uuid.uuid4().hex,
            "allowed_roles": ["public_employee"],
        },
    )
    assert msg_id

    # Worker 1 reads message but crashes before XACK
    jobs = await read_ingest_jobs(consumer_name="worker-1", count=1, block_ms=500)
    assert len(jobs) == 1
    assert jobs[0].message_id == msg_id
    assert jobs[0].payload["job_id"] == job_id
    assert await get_pending_delivery_count(msg_id) == 1

    # Wait briefly and let Worker 2 reclaim the idle pending entry via XAUTOCLAIM
    await asyncio.sleep(0.05)
    claimed = await claim_stale_ingest_jobs(consumer_name="worker-2", min_idle_ms=10, count=5)
    assert len(claimed) == 1
    assert claimed[0].message_id == msg_id
    assert await get_pending_delivery_count(msg_id) == 2

    # Once acked, pending count drops to 0
    acked = await ack_ingest_job(msg_id)
    assert acked == 1
    assert await get_pending_delivery_count(msg_id) == 0


@pytest.mark.asyncio
async def test_worker_retries_then_marks_failed_and_acks_after_max_retries():
    settings = get_settings()
    r = get_redis_client()
    try:
        await r.delete(settings.ingest_queue_key)
    finally:
        await r.aclose()

    job_id = f"stream-retry-{uuid.uuid4().hex[:8]}"
    msg_id = await push_ingest_job(
        job_id,
        {
            "workspace_id": "ws_eng",
            "title": "Bad Doc",
            "source_filename": "bad.md",
            "content": "boom",
            "content_hash": uuid.uuid4().hex,
            "allowed_roles": ["public_employee"],
        },
    )
    jobs = await read_ingest_jobs(consumer_name="worker-a", count=1, block_ms=500)
    assert len(jobs) == 1

    with patch("app.workers.ingestion_worker.process_job", new=AsyncMock(side_effect=RuntimeError("boom"))):
        # Attempt 1 fails -> stays pending, status="retrying"
        handled_1 = await _handle_stream_job(jobs[0], max_retries=2)
        assert handled_1 is False
        assert (await get_job_status(job_id))["status"] == "retrying"
        assert await get_pending_delivery_count(msg_id) == 1

        # Attempt 2 reclaimed -> hits max_retries=2 -> marks failed and XACKs
        await asyncio.sleep(0.05)
        claimed = await claim_stale_ingest_jobs(consumer_name="worker-b", min_idle_ms=10, count=5)
        assert len(claimed) == 1
        handled_2 = await _handle_stream_job(claimed[0], max_retries=2)
        assert handled_2 is False
        status = await get_job_status(job_id)
        assert status["status"] == "failed"
        assert "boom" in status["error"]
        assert await get_pending_delivery_count(msg_id) == 0

    # Clean up group/stream for test hygiene
    r = get_redis_client()
    try:
        info = await r.xinfo_groups(settings.ingest_queue_key)
        assert any(g["name"] == INGEST_CONSUMER_GROUP for g in info)
        await r.delete(settings.ingest_queue_key)
    finally:
        await r.aclose()
