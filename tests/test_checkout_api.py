import asyncio
import uuid
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import hash_password
from app.models.product import Product
from app.models.user import User


def _signup(client: TestClient, email: str, password: str) -> None:
    response = client.post(
        "/auth/signup",
        json={"email": email, "full_name": "API Test User", "password": password},
    )
    assert response.status_code == 201


def _login(client: TestClient, email: str, password: str) -> None:
    client.cookies.clear()
    response = client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200


def test_checkout_is_user_scoped_and_cancel_restores_stock(
    api_client: TestClient,
    test_sessions: async_sessionmaker[AsyncSession],
) -> None:
    buyer_email = f"buyer-{uuid.uuid4().hex}@example.com"
    other_email = f"other-{uuid.uuid4().hex}@example.com"
    admin_email = f"admin-{uuid.uuid4().hex}@example.com"
    buyer_password = "buyer-password-123"
    admin_password = "admin-password-123"

    unauthenticated_write = api_client.post(
        "/categories",
        json={"name": "Books", "slug": f"books-{uuid.uuid4().hex}"},
    )
    assert unauthenticated_write.status_code == 401

    _signup(api_client, buyer_email, buyer_password)
    _login(api_client, buyer_email, buyer_password)
    non_admin_write = api_client.post(
        "/categories",
        json={"name": "Books", "slug": f"books-{uuid.uuid4().hex}"},
    )
    assert non_admin_write.status_code == 403

    async def create_admin() -> None:
        async with test_sessions() as session:
            session.add(
                User(
                    email=admin_email,
                    full_name="API Test Admin",
                    hashed_password=hash_password(admin_password),
                    is_admin=True,
                )
            )
            await session.commit()

    asyncio.run(create_admin())
    _login(api_client, admin_email, admin_password)

    category_response = api_client.post(
        "/categories",
        json={"name": "Books", "slug": f"books-{uuid.uuid4().hex}"},
    )
    assert category_response.status_code == 201
    category_id = category_response.json()["id"]

    product_response = api_client.post(
        "/products",
        json={
            "category_id": category_id,
            "name": "Test Book",
            "slug": f"test-book-{uuid.uuid4().hex}",
            "price": "12.50",
            "stock_quantity": 5,
        },
    )
    assert product_response.status_code == 201
    product_id = product_response.json()["id"]

    _login(api_client, buyer_email, buyer_password)
    add_item = api_client.post(
        "/cart/items",
        json={"product_id": product_id, "quantity": 2},
    )
    assert add_item.status_code == 200
    item_id = add_item.json()["items"][0]["id"]
    assert Decimal(str(add_item.json()["total"])) == Decimal("25.00")

    _signup(api_client, other_email, "other-password-123")
    _login(api_client, other_email, "other-password-123")
    other_cart = api_client.get("/cart")
    assert other_cart.status_code == 200
    assert other_cart.json()["items"] == []
    cross_user_delete = api_client.delete(f"/cart/items/{item_id}")
    assert cross_user_delete.status_code == 404

    _login(api_client, buyer_email, buyer_password)
    checkout = api_client.post(
        "/orders/checkout",
        json={
            "shipping_address": {
                "recipient_name": "Test Buyer",
                "phone": "1234567890",
                "address_line1": "1 Test Street",
                "address_line2": None,
                "city": "Test City",
                "region": "Test Region",
                "postal_code": "12345",
                "country": "Test Country",
            }
        },
    )
    assert checkout.status_code == 201
    order = checkout.json()
    order_id = order["id"]
    assert order["status"] == "pending"
    assert Decimal(str(order["total_amount"])) == Decimal("25.00")
    assert order["items"][0]["product_name"] == "Test Book"

    empty_cart = api_client.get("/cart")
    assert empty_cart.status_code == 200
    assert empty_cart.json()["items"] == []

    async def get_stock() -> int:
        async with test_sessions() as session:
            return await session.scalar(select(Product.stock_quantity).where(Product.id == product_id))

    assert asyncio.run(get_stock()) == 3

    _login(api_client, other_email, "other-password-123")
    other_order = api_client.get(f"/orders/{order_id}")
    assert other_order.status_code == 404

    _login(api_client, buyer_email, buyer_password)
    cancellation = api_client.post(f"/orders/{order_id}/cancel")
    assert cancellation.status_code == 200
    assert cancellation.json()["status"] == "cancelled"
    assert asyncio.run(get_stock()) == 5

    repeated_cancellation = api_client.post(f"/orders/{order_id}/cancel")
    assert repeated_cancellation.status_code == 409
