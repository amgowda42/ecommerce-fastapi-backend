import uuid

from fastapi import Cookie, Depends, HTTPException, Request, status
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token
from app.db.database import get_db
from app.models.user import User


def get_redis(request: Request) -> Redis:
    redis_client = getattr(request.app.state, "redis", None)
    if redis_client is None:
        raise RuntimeError("Redis client is not initialized")
    return redis_client


CREDENTIALS_EXCEPTION = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Could not validate credentials",
)


async def get_current_user(
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Reads the access_token cookie (not an Authorization header) and returns the user."""
    if not access_token:
        raise CREDENTIALS_EXCEPTION

    payload = decode_token(access_token)
    if not payload or payload.get("type") != "access":
        raise CREDENTIALS_EXCEPTION

    raw_user_id = payload.get("sub")
    if not raw_user_id:
        raise CREDENTIALS_EXCEPTION

    try:
        user_id = uuid.UUID(raw_user_id)
    except ValueError:
        raise CREDENTIALS_EXCEPTION

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user or not user.is_active:
        raise CREDENTIALS_EXCEPTION

    return user


async def require_admin(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    return current_user
