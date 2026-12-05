import asyncio
import hashlib
import hmac
import uuid
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.razorpay import PaymentProviderError, capture_payment
from app.models.order import Order
from app.models.user import User


def test_authorized_razorpay_payment_is_captured(monkeypatch) -> None:
    calls = []

    async def request(method: str, path: str, payload=None):
        calls.append((method, path, payload))
        if method == "GET":
            return {
                "order_id": "order_rzp_test_123",
                "amount": 2500,
                "currency": "INR",
                "status": "authorized",
            }
        return {
            "order_id": "order_rzp_test_123",
            "amount": 2500,
            "currency": "INR",
            "status": "captured",
        }

    monkeypatch.setattr("app.core.razorpay._request", request)
    asyncio.run(
        capture_payment(
            "order_rzp_test_123",
            "pay_rzp_test_123",
            2500,
            "INR",
        )
    )

    assert calls == [
        ("GET", "/payments/pay_rzp_test_123", None),
        (
            "POST",
            "/payments/pay_rzp_test_123/capture",
            {"amount": 2500, "currency": "INR"},
        ),
    ]


def _login(client: TestClient, email: str, password: str) -> None:
    signup = client.post(
        "/auth/signup",
        json={"email": email, "full_name": "Payment Test User", "password": password},
    )
    assert signup.status_code == 201
    response = client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200


def test_razorpay_order_creation_and_payment_verification(
    api_client: TestClient,
    test_sessions: async_sessionmaker[AsyncSession],
    monkeypatch,
) -> None:
    email = f"payment-{uuid.uuid4().hex}@example.com"
    password = "payment-password-123"
    _login(api_client, email, password)
    monkeypatch.setattr(settings, "razorpay_key_id", "rzp_test_public")
    monkeypatch.setattr(settings, "razorpay_key_secret", "test-secret")

    async def create_order(amount: int, currency: str, receipt: str, expire_by: int) -> str:
        assert amount == 2500
        assert currency == "INR"
        assert receipt
        assert expire_by > 0
        return "order_rzp_test_123"

    async def capture_payment(
        provider_order_id: str,
        provider_payment_id: str,
        amount: int,
        currency: str,
    ) -> None:
        assert provider_order_id == "order_rzp_test_123"
        assert provider_payment_id == "pay_rzp_test_123"
        assert amount == 2500
        assert currency == "INR"

    monkeypatch.setattr("app.api.orders.create_razorpay_order", create_order)
    monkeypatch.setattr("app.api.orders.capture_payment", capture_payment)

    async def create_pending_order() -> uuid.UUID:
        async with test_sessions() as session:
            user = await session.scalar(select(User).where(User.email == email))
            order = Order(
                user_id=user.id,
                status="pending",
                total_amount=Decimal("25.00"),
                shipping_name="Payment Test User",
                shipping_phone="1234567890",
                shipping_address_line1="1 Test Street",
                shipping_address_line2=None,
                shipping_city="Test City",
                shipping_region="Test Region",
                shipping_postal_code="12345",
                shipping_country="India",
            )
            session.add(order)
            await session.commit()
            return order.id

    order_id = asyncio.run(create_pending_order())
    payment_response = api_client.post(f"/orders/{order_id}/payment")
    assert payment_response.status_code == 201
    payment = payment_response.json()
    assert payment["razorpay_key_id"] == "rzp_test_public"
    assert payment["razorpay_order_id"] == "order_rzp_test_123"
    assert payment["amount"] == 2500
    assert payment["currency"] == "INR"

    repeated_creation = api_client.post(f"/orders/{order_id}/payment")
    assert repeated_creation.status_code == 201
    assert repeated_creation.json()["razorpay_order_id"] == "order_rzp_test_123"
    active_payment_cancel = api_client.post(f"/orders/{order_id}/cancel")
    assert active_payment_cancel.status_code == 409

    message = b"order_rzp_test_123|pay_rzp_test_123"
    signature = hmac.new(b"test-secret", message, hashlib.sha256).hexdigest()
    verified = api_client.post(
        f"/orders/{order_id}/payment/verify",
        json={
            "razorpay_order_id": "order_rzp_test_123",
            "razorpay_payment_id": "pay_rzp_test_123",
            "razorpay_signature": signature,
        },
    )
    assert verified.status_code == 200
    assert verified.json()["status"] == "paid"
    assert verified.json()["razorpay_payment_id"] == "pay_rzp_test_123"

    repeated = api_client.post(
        f"/orders/{order_id}/payment/verify",
        json={
            "razorpay_order_id": "order_rzp_test_123",
            "razorpay_payment_id": "pay_rzp_test_123",
            "razorpay_signature": signature,
        },
    )
    assert repeated.status_code == 200
    assert repeated.json()["status"] == "paid"


def test_invalid_razorpay_signature_does_not_mark_order_paid(
    api_client: TestClient,
    test_sessions: async_sessionmaker[AsyncSession],
    monkeypatch,
) -> None:
    email = f"payment-invalid-{uuid.uuid4().hex}@example.com"
    _login(api_client, email, "payment-password-123")
    monkeypatch.setattr(settings, "razorpay_key_id", "rzp_test_public")
    monkeypatch.setattr(settings, "razorpay_key_secret", "test-secret")

    async def create_order(amount: int, currency: str, receipt: str, expire_by: int) -> str:
        return "order_rzp_invalid_123"

    async def fail_capture(
        provider_order_id: str,
        provider_payment_id: str,
        amount: int,
        currency: str,
    ) -> None:
        raise PaymentProviderError("not captured")

    monkeypatch.setattr("app.api.orders.create_razorpay_order", create_order)
    monkeypatch.setattr("app.api.orders.capture_payment", fail_capture)

    async def create_pending_order() -> uuid.UUID:
        async with test_sessions() as session:
            user = await session.scalar(select(User).where(User.email == email))
            order = Order(
                user_id=user.id,
                status="pending",
                total_amount=Decimal("10.00"),
                shipping_name="Payment Test User",
                shipping_phone="1234567890",
                shipping_address_line1="1 Test Street",
                shipping_address_line2=None,
                shipping_city="Test City",
                shipping_region="Test Region",
                shipping_postal_code="12345",
                shipping_country="India",
            )
            session.add(order)
            await session.commit()
            return order.id

    order_id = asyncio.run(create_pending_order())
    payment_response = api_client.post(f"/orders/{order_id}/payment")
    assert payment_response.status_code == 201

    verification = api_client.post(
        f"/orders/{order_id}/payment/verify",
        json={
            "razorpay_order_id": "order_rzp_invalid_123",
            "razorpay_payment_id": "pay_rzp_invalid_123",
            "razorpay_signature": "not-a-valid-signature",
        },
    )
    assert verification.status_code == 400

    signature = hmac.new(
        b"test-secret",
        b"order_rzp_invalid_123|pay_rzp_invalid_123",
        hashlib.sha256,
    ).hexdigest()
    unconfirmed_payment = api_client.post(
        f"/orders/{order_id}/payment/verify",
        json={
            "razorpay_order_id": "order_rzp_invalid_123",
            "razorpay_payment_id": "pay_rzp_invalid_123",
            "razorpay_signature": signature,
        },
    )
    assert unconfirmed_payment.status_code == 502

    async def get_order_status() -> str:
        async with test_sessions() as session:
            order = await session.get(Order, order_id)
            return order.status

    assert asyncio.run(get_order_status()) == "pending"
