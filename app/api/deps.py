from collections.abc import AsyncGenerator

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_access_token
from app.db.session import AsyncSessionLocal, set_rls_context
from app.schemas.auth import CurrentUser

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> CurrentUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header",
        )
    try:
        payload = decode_access_token(credentials.credentials)
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        ) from exc

    user_id = payload.get("sub")
    email = payload.get("email")
    workspace_id = payload.get("workspace_id")
    roles = payload.get("roles")

    if not user_id or not email or not workspace_id or not isinstance(roles, list):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing required claims (sub, email, workspace_id, roles)",
        )

    return CurrentUser(
        user_id=str(user_id),
        email=str(email),
        workspace_id=str(workspace_id),
        roles=[str(r) for r in roles],
    )


def enforce_workspace_access(requested_workspace_id: str, user: CurrentUser) -> None:
    if requested_workspace_id != user.workspace_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-workspace access is forbidden",
        )


def require_roles(*allowed_roles: str):
    async def _checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not set(user.roles).intersection(allowed_roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient role permissions",
            )
        return user

    return _checker


async def get_rls_db(
    user: CurrentUser = Depends(get_current_user),
) -> AsyncGenerator[AsyncSession, None]:
    """Yield an async DB session scoped to the authenticated user's RLS context."""
    async with AsyncSessionLocal() as session:
        await set_rls_context(session, workspace_id=user.workspace_id, roles=user.roles)
        yield session
