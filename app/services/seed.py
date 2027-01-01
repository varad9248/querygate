import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.migrate import run_migrations
from app.db.models import User
from app.db.session import AsyncSessionLocal, set_rls_bypass
from app.services.ingestion import ingest_document

CORPUS_DIR = Path(__file__).resolve().parents[2] / "data" / "corpus"


def _is_localhost_db(database_url: str) -> bool:
    parsed = urlparse(database_url)
    host = (parsed.hostname or "").strip().lower()
    return host in {"localhost", "127.0.0.1", "::1"}


def _admin_password() -> str:
    env = os.environ.get("ENV", "development").strip().lower()
    db_url = os.environ.get("DATABASE_URL") or get_settings().database_url
    is_local = _is_localhost_db(db_url)
    pw = os.environ.get("SEED_ADMIN_PASSWORD", "").strip()
    if (env == "production" or not is_local) and (
        not pw or pw in {"password123", "change-me-admin-password"} or len(pw) < 12
    ):
        raise RuntimeError(
            "SECURITY: SEED_ADMIN_PASSWORD must be set to a strong password (>= 12 chars) "
            "in production or when DATABASE_URL is non-localhost."
        )
    return pw or "password123"


def _default_users() -> list[dict]:
    admin_pw = _admin_password()
    return [
        {
            "email": "alice.public@querygate.local",
            "password": "password123",
            "workspace_id": "ws_eng",
            "roles": ["public_employee"],
        },
        {
            "email": "bob.eng@querygate.local",
            "password": "password123",
            "workspace_id": "ws_eng",
            "roles": ["public_employee", "engineer"],
        },
        {
            "email": "carol.admin@querygate.local",
            "password": admin_pw,
            "workspace_id": "ws_eng",
            "roles": ["public_employee", "engineer", "admin"],
        },
        {
            "email": "dan.public@querygate.local",
            "password": "password123",
            "workspace_id": "ws_ops",
            "roles": ["public_employee"],
        },
        {
            "email": "eve.admin@querygate.local",
            "password": admin_pw,
            "workspace_id": "ws_ops",
            "roles": ["public_employee", "admin"],
        },
    ]


async def seed_users() -> None:
    async with AsyncSessionLocal() as session:
        for spec in _default_users():
            existing = (
                await session.execute(select(User).where(User.email == spec["email"]))
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    User(
                        email=spec["email"],
                        hashed_password=hash_password(spec["password"]),
                        workspace_id=spec["workspace_id"],
                        roles=spec["roles"],
                    )
                )
            elif "admin" in spec["roles"] and os.environ.get("SEED_ADMIN_PASSWORD", "").strip():
                # Keep existing admin password synced with SEED_ADMIN_PASSWORD
                existing.hashed_password = hash_password(spec["password"])
        await session.commit()


async def seed_corpus() -> tuple[int, int]:
    manifest_path = CORPUS_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    created_docs = 0
    dedup_docs = 0

    async with AsyncSessionLocal() as session:
        await set_rls_bypass(session)
        for entry in manifest["documents"]:
            file_path = CORPUS_DIR / entry["path"]
            content = file_path.read_text(encoding="utf-8")
            result = await ingest_document(
                session,
                workspace_id=entry["workspace_id"],
                title=entry["title"],
                source_filename=file_path.name,
                content=content,
                allowed_roles=entry["allowed_roles"],
            )
            if result.deduplicated:
                dedup_docs += 1
            else:
                created_docs += 1
    return created_docs, dedup_docs


async def seed_all() -> None:
    await run_migrations()
    await seed_users()
    created, deduped = await seed_corpus()
    print(f"Seed complete: users ensured, corpus created={created}, deduplicated={deduped}")


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(seed_all())
