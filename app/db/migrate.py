"""Programmatic Alembic migration runner (always uses owner/migration DB role)."""

import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.core.config import get_settings

ALEMBIC_INI_PATH = Path(__file__).resolve().parents[2] / "alembic.ini"


def _build_alembic_config(database_url: str | None = None) -> Config:
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option(
        "sqlalchemy.url",
        database_url or get_settings().effective_migration_database_url,
    )
    return cfg


def upgrade_head_sync(database_url: str | None = None) -> None:
    command.upgrade(_build_alembic_config(database_url), "head")


async def run_migrations(database_url: str | None = None) -> None:
    """Apply Alembic migrations up to head without blocking the event loop."""
    await asyncio.to_thread(upgrade_head_sync, database_url)


if __name__ == "__main__":
    upgrade_head_sync()
    print("Alembic migrations applied successfully (head).")
