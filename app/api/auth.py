import time

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.security import create_access_token, verify_password
from app.db.models import User
from app.db.session import get_db
from app.schemas.auth import CurrentUser, LoginRequest, TokenResponse
from app.services.queue import get_redis_client

router = APIRouter(prefix="/auth", tags=["auth"])


def get_trusted_client_ip(request: Request) -> str:
    """Use rightmost X-Forwarded-For hop (set by the trusted reverse proxy), not client-spoofable leftmost."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1]
    return request.client.host if request.client else "unknown"


async def _enforce_login_rate_limit(client_ip: str, email: str, limit_per_15m: int) -> None:
    if limit_per_15m <= 0:
        return
    bucket = int(time.time() // 900)
    normalized_email = email.strip().lower()
    keys = [
        f"ratelimit:login:ip:{client_ip}:{bucket}",
        f"ratelimit:login:email:{normalized_email}:{bucket}",
    ]
    client = get_redis_client()
    try:
        for key in keys:
            count = await client.incr(key)
            if count == 1:
                await client.expire(key, 900)
            if count > limit_per_15m:
                ttl = max(1, await client.ttl(key))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Too many login attempts. Retry in {ttl}s.",
                    headers={"Retry-After": str(ttl)},
                )
    finally:
        await client.aclose()


@router.post("/login", response_model=TokenResponse)
async def login(
    request: Request,
    payload: LoginRequest,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    settings = get_settings()
    client_ip = get_trusted_client_ip(request)
    await _enforce_login_rate_limit(client_ip, payload.email, settings.login_rate_limit_per_15m)

    stmt = select(User).where(User.email == payload.email.strip().lower())
    user = (await db.execute(stmt)).scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    token = create_access_token(
        subject=str(user.id),
        email=user.email,
        workspace_id=user.workspace_id,
        roles=list(user.roles),
    )
    return TokenResponse(
        access_token=token,
        workspace_id=user.workspace_id,
        roles=list(user.roles),
    )


@router.get("/me", response_model=CurrentUser)
async def get_me(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    return user
