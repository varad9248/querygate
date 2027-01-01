"""Redis-backed per-(user, IP) query rate limiting and global daily LLM cap."""

from datetime import datetime, timezone
import time

from fastapi import HTTPException, status

from app.services.queue import get_redis_client


def global_daily_llm_key() -> str:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return f"ratelimit:global:gemini:{today}"


async def enforce_query_rate_limit(user_id: str, client_ip: str, limit_per_hour: int) -> None:
    """Per-(user_id, client_ip) Redis fixed-window limiter so shared demo visitors don't block each other."""
    if limit_per_hour <= 0:
        return
    bucket = int(time.time() // 3600)
    identity_key = f"ratelimit:query:{user_id}:{client_ip}:{bucket}"
    client = get_redis_client()
    try:
        count = await client.incr(identity_key)
        if count == 1:
            await client.expire(identity_key, 3600)
        if count > limit_per_hour:
            ttl = max(1, await client.ttl(identity_key))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Demo is temporarily busy or rate-limited — please try again shortly.",
                headers={"Retry-After": str(ttl)},
            )
    finally:
        await client.aclose()


async def check_global_daily_llm_limit(limit: int) -> None:
    """Return 429 before invoking Gemini when the global daily spend cap is reached."""
    if limit <= 0:
        return
    key = global_daily_llm_key()
    client = get_redis_client()
    try:
        raw = await client.get(key)
        if raw is not None and int(raw) >= limit:
            ttl = max(1, await client.ttl(key))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Demo is temporarily busy or daily quota is reached — please try again shortly.",
                headers={"Retry-After": str(ttl)},
            )
    finally:
        await client.aclose()


async def increment_global_daily_llm_count() -> None:
    key = global_daily_llm_key()
    client = get_redis_client()
    try:
        count = await client.incr(key)
        if count == 1:
            await client.expire(key, 86400)
    finally:
        await client.aclose()
