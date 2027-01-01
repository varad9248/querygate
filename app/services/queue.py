from dataclasses import dataclass
import json
import os
import socket
from typing import Any

import redis.asyncio as aioredis
from redis.exceptions import ResponseError

from app.core.config import get_settings

JOB_KEY_PREFIX = "querygate:ingest:job:"
JOB_TTL_SECONDS = 86400
INGEST_CONSUMER_GROUP = "querygate-workers"
MAX_INGEST_RETRIES = 3
DEFAULT_CLAIM_IDLE_MS = 30_000


@dataclass(frozen=True)
class StreamJob:
    message_id: str
    payload: dict[str, Any]


def default_consumer_name() -> str:
    return f"{socket.gethostname()}-{os.getpid()}"


def get_redis_client() -> aioredis.Redis:
    settings = get_settings()
    return aioredis.from_url(settings.redis_url, decode_responses=True)


async def ensure_consumer_group(
    client: aioredis.Redis | None = None,
    *,
    stream_key: str | None = None,
    group_name: str = INGEST_CONSUMER_GROUP,
) -> None:
    """Create the Redis Stream and consumer group idempotently."""
    target_stream = stream_key or get_settings().ingest_queue_key
    owns_client = client is None
    conn = client or get_redis_client()
    try:
        await conn.xgroup_create(target_stream, group_name, id="0", mkstream=True)
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise
    finally:
        if owns_client:
            await conn.aclose()


async def push_ingest_job(job_id: str, payload: dict[str, Any]) -> str:
    """Persist job status hash and enqueue the job on the Redis Stream via XADD."""
    settings = get_settings()
    client = get_redis_client()
    try:
        job_key = f"{JOB_KEY_PREFIX}{job_id}"
        await client.hset(
            job_key,
            mapping={
                "status": "queued",
                "workspace_id": payload["workspace_id"],
                "content_hash": payload["content_hash"],
                "attempts": "0",
            },
        )
        await client.expire(job_key, JOB_TTL_SECONDS)
        message_id = await client.xadd(
            settings.ingest_queue_key,
            {"payload": json.dumps({"job_id": job_id, **payload})},
        )
        return str(message_id)
    finally:
        await client.aclose()


def _parse_stream_entries(entries: list[tuple[str, dict[str, str]]]) -> list[StreamJob]:
    jobs: list[StreamJob] = []
    for msg_id, fields in entries:
        raw = fields.get("payload")
        if raw is None:
            continue
        jobs.append(StreamJob(message_id=str(msg_id), payload=json.loads(raw)))
    return jobs


async def read_ingest_jobs(
    *,
    consumer_name: str | None = None,
    count: int = 1,
    block_ms: int = 2000,
    group_name: str = INGEST_CONSUMER_GROUP,
) -> list[StreamJob]:
    """Read new undelivered jobs via XREADGROUP (never removes entries until XACK)."""
    settings = get_settings()
    consumer = consumer_name or default_consumer_name()
    client = get_redis_client()
    try:
        await ensure_consumer_group(
            client, stream_key=settings.ingest_queue_key, group_name=group_name
        )
        response = await client.xreadgroup(
            groupname=group_name,
            consumername=consumer,
            streams={settings.ingest_queue_key: ">"},
            count=count,
            block=block_ms,
        )
        if not response:
            return []
        entries = response[0][1]
        return _parse_stream_entries(entries)
    finally:
        await client.aclose()


async def claim_stale_ingest_jobs(
    *,
    consumer_name: str | None = None,
    min_idle_ms: int = DEFAULT_CLAIM_IDLE_MS,
    count: int = 10,
    group_name: str = INGEST_CONSUMER_GROUP,
) -> list[StreamJob]:
    """Recover pending entries left idle by crashed workers using XAUTOCLAIM."""
    settings = get_settings()
    consumer = consumer_name or default_consumer_name()
    client = get_redis_client()
    try:
        await ensure_consumer_group(
            client, stream_key=settings.ingest_queue_key, group_name=group_name
        )
        # redis-py returns (next_start_id, [(msg_id, fields), ...], deleted_ids)
        result = await client.xautoclaim(
            name=settings.ingest_queue_key,
            groupname=group_name,
            consumername=consumer,
            min_idle_time=min_idle_ms,
            start_id="0-0",
            count=count,
        )
        entries = result[1] if isinstance(result, (list, tuple)) and len(result) >= 2 else []
        return _parse_stream_entries(entries)
    finally:
        await client.aclose()


async def ack_ingest_job(
    message_id: str,
    *,
    group_name: str = INGEST_CONSUMER_GROUP,
) -> int:
    """Acknowledge a processed job so it is removed from the Pending Entries List (PEL)."""
    settings = get_settings()
    client = get_redis_client()
    try:
        return int(await client.xack(settings.ingest_queue_key, group_name, message_id))
    finally:
        await client.aclose()


async def get_pending_delivery_count(
    message_id: str,
    *,
    group_name: str = INGEST_CONSUMER_GROUP,
) -> int:
    """Return how many times a pending message has been delivered (for retry limits)."""
    settings = get_settings()
    client = get_redis_client()
    try:
        pending = await client.xpending_range(
            settings.ingest_queue_key,
            group_name,
            min=message_id,
            max=message_id,
            count=1,
        )
        if not pending:
            return 0
        return int(pending[0].get("times_delivered", 0))
    finally:
        await client.aclose()


async def update_job_status(job_id: str, fields: dict[str, Any]) -> None:
    client = get_redis_client()
    try:
        job_key = f"{JOB_KEY_PREFIX}{job_id}"
        serialized = {k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in fields.items()}
        await client.hset(job_key, mapping=serialized)
        await client.expire(job_key, JOB_TTL_SECONDS)
    finally:
        await client.aclose()


async def get_job_status(job_id: str) -> dict[str, str]:
    client = get_redis_client()
    try:
        return await client.hgetall(f"{JOB_KEY_PREFIX}{job_id}")
    finally:
        await client.aclose()
