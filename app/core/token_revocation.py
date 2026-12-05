import math
from datetime import datetime, timezone

from redis.asyncio import Redis

REFRESH_REVOCATION_KEY_PREFIX = "revoked:refresh:"


async def revoke_refresh_token(redis_client: Redis, payload: dict) -> bool:
    token_id = payload.get("jti")
    expires_at = payload.get("exp")
    if (
        not isinstance(token_id, str)
        or not token_id
        or isinstance(expires_at, bool)
        or not isinstance(expires_at, (int, float))
    ):
        return False

    ttl = math.ceil(expires_at - datetime.now(timezone.utc).timestamp())
    if ttl <= 0:
        return False

    result = await redis_client.set(
        f"{REFRESH_REVOCATION_KEY_PREFIX}{token_id}",
        "1",
        ex=ttl,
        nx=True,
    )
    return result is not None
