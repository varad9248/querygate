import asyncio
import logging
import sys

from app.db.session import AsyncSessionLocal
from app.services.ingestion import process_job
from app.services.queue import pop_ingest_job

logger = logging.getLogger("querygate.worker")


async def run_once(timeout_seconds: int = 1) -> bool:
    """Pop and process a single ingestion job from Redis. Returns True if a job was handled."""
    job = await pop_ingest_job(timeout_seconds=timeout_seconds)
    if job is None:
        return False
    async with AsyncSessionLocal() as session:
        result = await process_job(session, job)
        logger.info(
            "Processed job %s: doc=%s chunks=%d deduplicated=%s",
            job["job_id"],
            result.document_id,
            result.chunks_created,
            result.deduplicated,
        )
    return True


async def worker_loop() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logger.info("QueryGate ingestion worker started")
    while True:
        try:
            await run_once(timeout_seconds=5)
        except Exception:
            logger.exception("Error while processing ingestion job")
            await asyncio.sleep(1)


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(worker_loop())
