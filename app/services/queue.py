import json
from typing import Any

import redis.asyncio as aioredis

from app.core.config import get_settings

JOB_KEY_PREFIX = "querygate:ingest:job:"
JOB_TTL_SECONDS = 86400


def get_redis_client() -> aioredis.Redis:
    settings = get_settings()
    return aioredis.from_url(settings.redis_url, decode_responses=True)


async def push_ingest_job(job_id: str, payload: dict[str, Any]) -> None:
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
            },
        )
        await client.expire(job_key, JOB_TTL_SECONDS)
        await client.lpush(settings.ingest_queue_key, json.dumps({"job_id": job_id, **payload}))
    finally:
        await client.aclose()


async def pop_ingest_job(timeout_seconds: int = 2) -> dict[str, Any] | None:
    settings = get_settings()
    client = get_redis_client()
    try:
        result = await client.brpop(settings.ingest_queue_key, timeout=timeout_seconds)
        if result is None:
            return None
        _, raw_payload = result
        return json.loads(raw_payload)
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
