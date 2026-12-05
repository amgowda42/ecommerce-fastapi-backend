import asyncio
import uuid
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.category import Category
from app.models.product import Product


def _signup_and_login(client: TestClient, email: str, password: str) -> None:
    signup = client.post(
        "/auth/signup",
        json={"email": email, "full_name": "Catalog Test User", "password": password},
    )
    assert signup.status_code == 201
    login = client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200


async def _create_products(
    sessions: async_sessionmaker[AsyncSession],
    *,
    active_stock: int = 5,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    async with sessions() as session:
        category = Category(name="Test Category", slug=f"test-category-{uuid.uuid4().hex}")
        session.add(category)
        await session.flush()

        active_product = Product(
            category_id=category.id,
            name="Active Product",
            slug=f"active-product-{uuid.uuid4().hex}",
            price=Decimal("12.50"),
            stock_quantity=active_stock,
            is_active=True,
        )
        inactive_product = Product(
            category_id=category.id,
            name="Inactive Product",
            slug=f"inactive-product-{uuid.uuid4().hex}",
            price=Decimal("8.00"),
            stock_quantity=5,
            is_active=False,
        )
        session.add_all((active_product, inactive_product))
        await session.commit()
        return category.id, active_product.id, inactive_product.id


def test_catalog_reads_are_public_inactive_products_are_hidden_and_writes_are_admin_only(
    api_client: TestClient,
    test_sessions: async_sessionmaker[AsyncSession],
) -> None:
    category_id, active_id, inactive_id = asyncio.run(_create_products(test_sessions))

    categories = api_client.get("/categories")
    assert categories.status_code == 200
    assert any(category["id"] == str(category_id) for category in categories.json())

    products = api_client.get("/products")
    assert products.status_code == 200
    product_ids = {product["id"] for product in products.json()}
    assert str(active_id) in product_ids
    assert str(inactive_id) not in product_ids
    assert api_client.get(f"/products/{active_id}").status_code == 200
    assert api_client.get(f"/products/{inactive_id}").status_code == 404

    category_payload = {"name": "Blocked Category", "slug": f"blocked-{uuid.uuid4().hex}"}
    product_payload = {
        "category_id": str(category_id),
        "name": "Blocked Product",
        "slug": f"blocked-{uuid.uuid4().hex}",
        "price": "1.00",
        "stock_quantity": 1,
    }
    assert api_client.post("/categories", json=category_payload).status_code == 401
    assert api_client.post("/products", json=product_payload).status_code == 401

    _signup_and_login(
        api_client,
        f"catalog-{uuid.uuid4().hex}@example.com",
        "catalog-password-123",
    )
    assert api_client.post("/categories", json=category_payload).status_code == 403
    assert api_client.post("/products", json=product_payload).status_code == 403


def test_cart_quantity_stock_limits_and_user_isolation(
    api_client: TestClient,
    test_sessions: async_sessionmaker[AsyncSession],
) -> None:
    _, product_id, _ = asyncio.run(_create_products(test_sessions, active_stock=5))
    owner_email = f"cart-owner-{uuid.uuid4().hex}@example.com"
    owner_password = "cart-owner-password-123"
    _signup_and_login(api_client, owner_email, owner_password)

    first_add = api_client.post(
        "/cart/items",
        json={"product_id": str(product_id), "quantity": 2},
    )
    assert first_add.status_code == 200
    item_id = first_add.json()["items"][0]["id"]

    duplicate_add = api_client.post(
        "/cart/items",
        json={"product_id": str(product_id), "quantity": 2},
    )
    assert duplicate_add.status_code == 200
    assert duplicate_add.json()["items"][0]["quantity"] == 4
    assert Decimal(str(duplicate_add.json()["total"])) == Decimal("50.00")

    over_stock_add = api_client.post(
        "/cart/items",
        json={"product_id": str(product_id), "quantity": 2},
    )
    assert over_stock_add.status_code == 409
    unchanged_cart = api_client.get("/cart").json()
    assert unchanged_cart["items"][0]["quantity"] == 4

    valid_update = api_client.patch(f"/cart/items/{item_id}", json={"quantity": 5})
    assert valid_update.status_code == 200
    over_stock_update = api_client.patch(f"/cart/items/{item_id}", json={"quantity": 6})
    assert over_stock_update.status_code == 409

    other_email = f"cart-other-{uuid.uuid4().hex}@example.com"
    _signup_and_login(api_client, other_email, "cart-other-password-123")
    assert api_client.get("/cart").json()["items"] == []
    assert api_client.patch(f"/cart/items/{item_id}", json={"quantity": 1}).status_code == 404
    assert api_client.delete(f"/cart/items/{item_id}").status_code == 404

    api_client.cookies.clear()
    relogin = api_client.post(
        "/auth/login",
        json={"email": owner_email, "password": owner_password},
    )
    assert relogin.status_code == 200
    owner_cart = api_client.get("/cart").json()
    assert owner_cart["items"][0]["quantity"] == 5
