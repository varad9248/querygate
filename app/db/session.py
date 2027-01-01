from collections.abc import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings

settings = get_settings()

engine = create_async_engine(settings.database_url, echo=False, pool_pre_ping=True)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def set_rls_context(
    session: AsyncSession,
    *,
    workspace_id: str,
    roles: list[str],
) -> None:
    """Set transaction-local PostgreSQL session GUCs used by Row-Level Security policies."""
    roles_csv = ",".join(sorted({r.strip() for r in roles if r.strip()}))
    await session.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"),
        {"ws": workspace_id},
    )
    await session.execute(
        text("SELECT set_config('app.user_roles', :roles, true)"),
        {"roles": roles_csv},
    )


async def set_rls_bypass(session: AsyncSession) -> None:
    """Explicitly bypass RLS inside the current transaction for trusted seed/worker ops."""
    await session.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
