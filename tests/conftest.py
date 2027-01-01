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
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings


def _replace_db_path(url: str, db_name: str) -> str:
    parsed = urlparse(url)
    return urlunparse(parsed._replace(path=f"/{db_name}"))


def _with_credentials(url: str, user: str, password: str) -> str:
    parsed = urlparse(url)
    host_port = f"{parsed.hostname}:{parsed.port}" if parsed.port else (parsed.hostname or "localhost")
    return urlunparse(parsed._replace(netloc=f"{user}:{password}@{host_port}"))


def _derive_owner_test_url() -> str:
    explicit = os.environ.get("TEST_MIGRATION_DATABASE_URL") or os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit
    base = get_settings().effective_migration_database_url
    return _replace_db_path(base, "querygate_test")


def _derive_worker_test_url(owner_url: str) -> str:
    explicit = os.environ.get("TEST_WORKER_DATABASE_URL")
    if explicit:
        return explicit
    return _with_credentials(owner_url, "querygate_worker", "querygate_worker_pw")


def _derive_app_test_url(owner_url: str) -> str:
    explicit = os.environ.get("TEST_APP_DATABASE_URL")
    if explicit:
        return explicit
    return _with_credentials(owner_url, "querygate_app", "querygate_app_pw")


# Owner runs migrations & truncate; worker runs seeding/ingestion; API runs as NOSUPERUSER NOBYPASSRLS!
TEST_OWNER_URL = _derive_owner_test_url()
TEST_WORKER_URL = _derive_worker_test_url(TEST_OWNER_URL)
TEST_APP_URL = _derive_app_test_url(TEST_OWNER_URL)

os.environ["MIGRATION_DATABASE_URL"] = TEST_OWNER_URL
os.environ["WORKER_DATABASE_URL"] = TEST_WORKER_URL
os.environ["DATABASE_URL"] = TEST_APP_URL
os.environ["INGEST_QUEUE_KEY"] = "querygate:ingest:test_queue"
get_settings.cache_clear()

from app.db.migrate import run_migrations  # noqa: E402
from app.db.session import engine, worker_engine  # noqa: E402
from app.main import app  # noqa: E402
from app.services.seed import seed_corpus, seed_users  # noqa: E402

# Test inspection session uses owner role so test assertions can inspect RLS-protected tables;
# ALL FastAPI API requests continue running strictly as querygate_app (NOSUPERUSER NOBYPASSRLS).
owner_test_engine = create_async_engine(TEST_OWNER_URL, echo=False, pool_pre_ping=True)
OwnerTestSessionLocal = async_sessionmaker(
    owner_test_engine, expire_on_commit=False, class_=AsyncSession
)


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
    _ensure_test_database_exists(TEST_OWNER_URL)
    await run_migrations(TEST_OWNER_URL)

    # Start every pytest session from a clean querygate_test state (using owner role)
    owner_engine = create_async_engine(TEST_OWNER_URL, echo=False)
    try:
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE TABLE query_logs, audit_logs, tickets, approval_requests, "
                    "document_chunks, documents, users RESTART IDENTITY CASCADE"
                )
            )
    finally:
        await owner_engine.dispose()

    await seed_users()
    await seed_corpus()

    from app.services.queue import get_redis_client

    r = get_redis_client()
    try:
        await r.delete(get_settings().ingest_queue_key)
    finally:
        await r.aclose()
    yield
    await engine.dispose()
    await worker_engine.dispose()
    await owner_test_engine.dispose()


@pytest_asyncio.fixture
async def db_session():
    async with OwnerTestSessionLocal() as session:
        yield session


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def login_as(client: AsyncClient, email: str, password: str = "password123") -> dict:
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
