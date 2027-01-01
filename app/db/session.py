from collections.abc import AsyncGenerator

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from app.core.config import get_settings

settings = get_settings()

engine = create_async_engine(settings.database_url, echo=False, pool_pre_ping=True)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

worker_engine = create_async_engine(
    settings.effective_worker_database_url, echo=False, pool_pre_ping=True
)
WorkerSessionLocal = async_sessionmaker(
    worker_engine, expire_on_commit=False, class_=AsyncSession
)


@event.listens_for(Session, "after_begin")
def _apply_rls_on_begin(session: Session, transaction, connection) -> None:
    """Re-apply transaction-local RLS GUCs at the start of every transaction on the session."""
    ctx = session.info.get("rls_context")
    if not ctx:
        return
    workspace_id, roles_csv = ctx
    connection.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"),
        {"ws": workspace_id},
    )
    connection.execute(
        text("SELECT set_config('app.user_roles', :roles, true)"),
        {"roles": roles_csv},
    )


async def set_rls_context(
    session: AsyncSession,
    *,
    workspace_id: str,
    roles: list[str],
) -> None:
    """Bind RLS context to the session (re-applied on every new transaction) and current tx."""
    roles_csv = ",".join(sorted({r.strip() for r in roles if r.strip()}))
    session.sync_session.info["rls_context"] = (workspace_id, roles_csv)
    await session.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"),
        {"ws": workspace_id},
    )
    await session.execute(
        text("SELECT set_config('app.user_roles', :roles, true)"),
        {"roles": roles_csv},
    )


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
