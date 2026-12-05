import asyncio
import os
from pathlib import Path
from typing import Iterator
from urllib.parse import urlparse

import pytest
from alembic import command
from alembic.config import Config
from redis.asyncio import Redis
from sqlalchemy import delete
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.testclient import TestClient

from app.core.config import settings
from app.models.cart import Cart
from app.models.cart_item import CartItem
from app.models.category import Category
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.payment_attempt import PaymentAttempt
from app.models.product import Product
from app.models.user import User

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def test_redis_url() -> str:
    redis_url = os.getenv("TEST_REDIS_URL", "redis://localhost:6380/1")
    if urlparse(redis_url).path != "/1":
        raise pytest.UsageError("TEST_REDIS_URL must use Redis database index 1")
    if redis_url == settings.redis_url:
        raise pytest.UsageError("TEST_REDIS_URL must not point at the application Redis database")
    return redis_url


@pytest.fixture(scope="session")
def test_sessions() -> Iterator[async_sessionmaker[AsyncSession]]:
    raw_database_url = os.getenv("TEST_DATABASE_URL")
    if not raw_database_url:
        raise pytest.UsageError(
            "Set TEST_DATABASE_URL to a dedicated ecommerce_test_db before running tests"
        )

    test_url = make_url(raw_database_url)
    if test_url.drivername != "postgresql+asyncpg" or test_url.database != "ecommerce_test_db":
        raise pytest.UsageError(
            "TEST_DATABASE_URL must be a PostgreSQL asyncpg URL for ecommerce_test_db"
        )
    if test_url == make_url(settings.database_url):
        raise pytest.UsageError("Tests must not use the application database")

    original_database_url = settings.database_url
    settings.database_url = raw_database_url
    try:
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    finally:
        settings.database_url = original_database_url

    engine = create_async_engine(raw_database_url, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    yield sessions
    asyncio.run(engine.dispose())


async def _clear_test_data(
    sessions: async_sessionmaker[AsyncSession],
    redis_url: str,
) -> None:
    async with sessions() as session:
        for model in (PaymentAttempt, OrderItem, Order, CartItem, Cart, Product, Category, User):
            await session.execute(delete(model))
        await session.commit()

    redis_client = Redis.from_url(redis_url, decode_responses=True)
    try:
        await redis_client.flushdb()
    finally:
        await redis_client.aclose()


@pytest.fixture(autouse=True)
def isolate_test_data(
    test_sessions: async_sessionmaker[AsyncSession],
    test_redis_url: str,
) -> Iterator[None]:
    asyncio.run(_clear_test_data(test_sessions, test_redis_url))
    yield
    asyncio.run(_clear_test_data(test_sessions, test_redis_url))


@pytest.fixture
def api_client(
    test_sessions: async_sessionmaker[AsyncSession],
    test_redis_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    from app.db.database import get_db
    from app.main import app

    async def override_get_db() -> Iterator[AsyncSession]:
        async with test_sessions() as session:
            yield session

    monkeypatch.setattr(settings, "redis_url", test_redis_url)
    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_db, None)
