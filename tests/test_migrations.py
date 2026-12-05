import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.order import Order
from app.models.payment_attempt import PaymentAttempt
from app.models.user import User


def test_payment_attempt_migration_enforces_positive_amount(
    test_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async def insert_invalid_attempt() -> None:
        async with test_sessions() as session:
            user = User(
                email=f"migration-{uuid.uuid4().hex}@example.com",
                full_name="Migration Test User",
                hashed_password="unused",
            )
            session.add(user)
            await session.flush()

            order = Order(
                user_id=user.id,
                status="pending",
                total_amount=Decimal("10.00"),
                shipping_name="Migration Test User",
                shipping_phone="1234567890",
                shipping_address_line1="1 Test Street",
                shipping_address_line2=None,
                shipping_city="Test City",
                shipping_region="Test Region",
                shipping_postal_code="12345",
                shipping_country="India",
            )
            session.add(order)
            await session.flush()
            session.add(
                PaymentAttempt(
                    order_id=order.id,
                    provider_order_id=f"order_{uuid.uuid4().hex}",
                    amount_minor=0,
                    currency="INR",
                    status="created",
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
                )
            )
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()

    asyncio.run(insert_invalid_attempt())
