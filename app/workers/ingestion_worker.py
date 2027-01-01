import asyncio
import logging
import sys

from app.db.session import WorkerSessionLocal
from app.services.ingestion import process_job
from app.services.queue import (
    DEFAULT_CLAIM_IDLE_MS,
    MAX_INGEST_RETRIES,
    StreamJob,
    ack_ingest_job,
    claim_stale_ingest_jobs,
    default_consumer_name,
    get_pending_delivery_count,
    read_ingest_jobs,
    update_job_status,
)

logger = logging.getLogger("querygate.worker")


async def _handle_stream_job(
    entry: StreamJob,
    *,
    max_retries: int = MAX_INGEST_RETRIES,
) -> bool:
    """Process one stream entry with retry limit enforcement and XACK on completion or dead-letter."""
    job_id = str(entry.payload.get("job_id", "unknown"))
    deliveries = await get_pending_delivery_count(entry.message_id)
    if deliveries > max_retries:
        logger.error(
            "Job %s (msg=%s) exceeded max retries (%d); marking failed and acknowledging",
            job_id,
            entry.message_id,
            max_retries,
        )
        await update_job_status(
            job_id,
            {
                "status": "failed",
                "error": f"Exceeded max delivery attempts ({max_retries})",
                "attempts": deliveries,
            },
        )
        await ack_ingest_job(entry.message_id)
        return True

    await update_job_status(job_id, {"status": "processing", "attempts": deliveries})
    try:
        async with WorkerSessionLocal() as session:
            result = await process_job(session, entry.payload)
        await ack_ingest_job(entry.message_id)
        logger.info(
            "Processed job %s (msg=%s): doc=%s chunks=%d deduplicated=%s",
            job_id,
            entry.message_id,
            result.document_id,
            result.chunks_created,
            result.deduplicated,
        )
        return True
    except Exception as exc:
        logger.exception(
            "Failed processing job %s (msg=%s, attempt %d/%d)",
            job_id,
            entry.message_id,
            deliveries,
            max_retries,
        )
        if deliveries >= max_retries:
            await update_job_status(
                job_id,
                {"status": "failed", "error": str(exc)[:300], "attempts": deliveries},
            )
            await ack_ingest_job(entry.message_id)
        else:
            await update_job_status(
                job_id,
                {"status": "retrying", "error": str(exc)[:300], "attempts": deliveries},
            )
        return False


async def run_once(
    timeout_seconds: int = 1,
    *,
    consumer_name: str | None = None,
    min_idle_ms: int = DEFAULT_CLAIM_IDLE_MS,
    max_retries: int = MAX_INGEST_RETRIES,
) -> bool:
    """Recover a stale pending job or read a new job from Redis Streams. Returns True if handled."""
    consumer = consumer_name or default_consumer_name()
    claimed = await claim_stale_ingest_jobs(
        consumer_name=consumer, min_idle_ms=min_idle_ms, count=1
    )
    if claimed:
        return await _handle_stream_job(claimed[0], max_retries=max_retries)

    jobs = await read_ingest_jobs(
        consumer_name=consumer, count=1, block_ms=max(0, timeout_seconds * 1000)
    )
    if not jobs:
        return False
    return await _handle_stream_job(jobs[0], max_retries=max_retries)


async def worker_loop() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    consumer = default_consumer_name()
    logger.info("QueryGate Redis Streams ingestion worker started (consumer=%s)", consumer)
    while True:
        try:
            await run_once(timeout_seconds=5, consumer_name=consumer)
        except Exception:
            logger.exception("Error while processing ingestion job")
            await asyncio.sleep(1)


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(worker_loop())
