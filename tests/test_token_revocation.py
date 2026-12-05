import time
import unittest

from app.core.token_revocation import REFRESH_REVOCATION_KEY_PREFIX, revoke_refresh_token


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, tuple[str, int]] = {}

    async def set(self, key: str, value: str, ex: int, nx: bool) -> bool | None:
        if nx and key in self.values:
            return None
        self.values[key] = (value, ex)
        return True


class RevokeRefreshTokenTests(unittest.IsolatedAsyncioTestCase):
    async def test_token_is_revoked_only_once_until_expiry(self) -> None:
        redis_client = FakeRedis()
        payload = {"jti": "token-id", "exp": int(time.time()) + 60}

        self.assertTrue(await revoke_refresh_token(redis_client, payload))
        self.assertFalse(await revoke_refresh_token(redis_client, payload))
        self.assertEqual(
            redis_client.values[f"{REFRESH_REVOCATION_KEY_PREFIX}token-id"][0],
            "1",
        )

    async def test_missing_or_expired_claims_are_not_stored(self) -> None:
        redis_client = FakeRedis()

        self.assertFalse(await revoke_refresh_token(redis_client, {"exp": int(time.time()) + 60}))
        self.assertFalse(
            await revoke_refresh_token(redis_client, {"jti": "expired", "exp": int(time.time()) - 1})
        )
        self.assertEqual(redis_client.values, {})
