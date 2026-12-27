"""Role-scoped Redis semantic cache using bge-small-en-v1.5 384-dim embeddings.

Security invariant:
    Cache buckets are strictly partitioned by (workspace_id, roles_hash) where
    roles_hash = sha256(sorted unique roles). A cached response written for an
    admin can NEVER be matched or returned to a public_employee or engineer.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import time
from typing import Any

from app.core.config import get_settings
from app.services.queue import get_redis_client

CACHE_PREFIX = "semcache"
MAX_ENTRIES_PER_BUCKET = 100


@dataclass(frozen=True)
class CachedAnswer:
    query: str
    answer: str
    citations: list[dict[str, Any]]
    similarity: float


def compute_roles_hash(roles: list[str]) -> str:
    canonical = ",".join(sorted({r.strip() for r in roles if r.strip()}))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def build_cache_key(workspace_id: str, roles: list[str]) -> str:
    return f"{CACHE_PREFIX}:{workspace_id}:{compute_roles_hash(roles)}"


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


async def lookup_semantic_cache(
    *,
    workspace_id: str,
    roles: list[str],
    query_embedding: list[float],
    similarity_threshold: float | None = None,
) -> CachedAnswer | None:
    """Return the highest-similarity cached entry within (workspace_id, roles_hash)."""
    settings = get_settings()
    if not settings.semantic_cache_enabled:
        return None

    threshold = (
        similarity_threshold
        if similarity_threshold is not None
        else settings.semantic_cache_similarity_threshold
    )
    key = build_cache_key(workspace_id, roles)
    now = time.time()

    client = get_redis_client()
    try:
        raw_items = await client.lrange(key, 0, MAX_ENTRIES_PER_BUCKET - 1)
    finally:
        await client.aclose()

    best_match: CachedAnswer | None = None
    best_sim = -1.0

    for raw in raw_items:
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:
            continue
        expires_at = float(entry.get("expires_at", 0.0))
        if expires_at and expires_at < now:
            continue
        vec = entry.get("embedding")
        if not isinstance(vec, list):
            continue
        sim = _cosine_similarity(query_embedding, vec)
        if sim >= threshold and sim > best_sim:
            best_sim = sim
            best_match = CachedAnswer(
                query=str(entry.get("query", "")),
                answer=str(entry.get("answer", "")),
                citations=list(entry.get("citations", [])),
                similarity=round(sim, 4),
            )

    return best_match


async def store_semantic_cache(
    *,
    workspace_id: str,
    roles: list[str],
    query: str,
    query_embedding: list[float],
    answer: str,
    citations: list[dict[str, Any]],
    ttl_seconds: int | None = None,
) -> None:
    """Store a grounded, non-abstained, non-approval response inside (workspace_id, roles_hash)."""
    settings = get_settings()
    if not settings.semantic_cache_enabled:
        return

    ttl = ttl_seconds if ttl_seconds is not None else settings.semantic_cache_ttl_seconds
    key = build_cache_key(workspace_id, roles)
    payload = {
        "query": query,
        "embedding": [round(float(v), 6) for v in query_embedding],
        "answer": answer,
        "citations": citations,
        "expires_at": time.time() + ttl,
    }

    client = get_redis_client()
    try:
        await client.lpush(key, json.dumps(payload))
        await client.ltrim(key, 0, MAX_ENTRIES_PER_BUCKET - 1)
        await client.expire(key, ttl)
    finally:
        await client.aclose()


async def invalidate_workspace_cache(workspace_id: str) -> int:
    """Delete all semantic cache buckets for a workspace (called on new document ingest)."""
    pattern = f"{CACHE_PREFIX}:{workspace_id}:*"
    deleted = 0
    client = get_redis_client()
    try:
        cursor = 0
        while True:
            cursor, keys = await client.scan(cursor=cursor, match=pattern, count=100)
            if keys:
                deleted += await client.delete(*keys)
            if cursor == 0:
                break
    finally:
        await client.aclose()
    return deleted
