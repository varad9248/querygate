import asyncio
import os
import sys
from urllib.parse import urlparse, urlunparse

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import psycopg
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.config import get_settings


def _derive_test_database_url() -> str:
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit
    base = get_settings().database_url
    parsed = urlparse(base)
    return urlunparse(parsed._replace(path="/querygate_test"))


# CRITICAL: Point Settings / SQLAlchemy engine at querygate_test and isolate Redis ingest queue
TEST_DB_URL = _derive_test_database_url()
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ["INGEST_QUEUE_KEY"] = "querygate:ingest:test_queue"
get_settings.cache_clear()

from app.db.migrate import run_migrations  # noqa: E402
from app.db.session import AsyncSessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.services.seed import seed_corpus, seed_users  # noqa: E402


def _ensure_test_database_exists(db_url: str) -> None:
    """Create querygate_test database if missing using psycopg autocommit."""
    sync_url = db_url.replace("postgresql+psycopg://", "postgresql://")
    parsed = urlparse(sync_url)
    db_name = parsed.path.lstrip("/")
    admin_url = urlunparse(parsed._replace(path="/postgres"))

    with psycopg.connect(admin_url, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (db_name,)
        ).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{db_name}"')


@pytest_asyncio.fixture(scope="session", autouse=True)
async def setup_database():
    _ensure_test_database_exists(TEST_DB_URL)
    await run_migrations()
    # Start every pytest session from a clean querygate_test state
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE TABLE query_logs, audit_logs, tickets, approval_requests, "
                "document_chunks, documents, users RESTART IDENTITY CASCADE"
            )
        )
    await seed_users()
    await seed_corpus()
    # Clear isolated Redis test ingest queue so stale jobs never leak between runs
    from app.services.queue import get_redis_client

    r = get_redis_client()
    try:
        await r.delete(get_settings().ingest_queue_key)
    finally:
        await r.aclose()
    yield
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session():
    async with AsyncSessionLocal() as session:
        yield session


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def login_as(client: AsyncClient, email: str, password: str = "password123") -> dict:
    # Reset login rate-limit keys for helper calls (dedicated rate-limit test calls /auth/login directly)
    from app.services.queue import get_redis_client

    r = get_redis_client()
    try:
        async for key in r.scan_iter("ratelimit:login:*"):
            await r.delete(key)
    finally:
        await r.aclose()

    resp = await client.post("/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
