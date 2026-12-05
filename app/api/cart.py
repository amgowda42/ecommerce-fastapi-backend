import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.db.database import get_db
from app.models.cart import Cart
from app.models.cart_item import CartItem
from app.models.product import Product
from app.models.user import User
from app.schemas.cart import CartItemAdd, CartItemUpdate, CartOut

router = APIRouter(prefix="/cart", tags=["cart"])


def _cart_query(user_id: uuid.UUID):
    return (
        select(Cart)
        .options(selectinload(Cart.items).selectinload(CartItem.product))
        .execution_options(populate_existing=True)
        .where(Cart.user_id == user_id)
    )


async def _get_or_create_cart(db: AsyncSession, user_id: uuid.UUID) -> Cart:
    cart_id = await db.scalar(select(Cart.id).where(Cart.user_id == user_id))
    if cart_id is None:
        db.add(Cart(user_id=user_id))
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            existing_cart_id = await db.scalar(select(Cart.id).where(Cart.user_id == user_id))
            if existing_cart_id is None:
                raise

    cart = await db.scalar(_cart_query(user_id))
    if cart is None:
        raise RuntimeError("Cart was not available after creating or retrieving it")
    return cart


async def _load_cart(db: AsyncSession, user_id: uuid.UUID) -> Cart:
    cart = await db.scalar(_cart_query(user_id))
    if cart is None:
        raise RuntimeError("Cart was not available after updating it")
    return cart


def _check_stock(product: Product, quantity: int) -> None:
    if not product.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Inactive products cannot be added to or updated in the cart",
        )
    if quantity > product.stock_quantity:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Requested quantity exceeds available stock ({product.stock_quantity})",
        )


@router.get("", response_model=CartOut)
async def get_cart(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Cart:
    return await _get_or_create_cart(db, current_user.id)


@router.post("/items", response_model=CartOut)
async def add_cart_item(
    payload: CartItemAdd,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Cart:
    product = await db.get(Product, payload.product_id)
    if not product or not product.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active product not found")

    cart = await _get_or_create_cart(db, current_user.id)
    cart = await db.scalar(select(Cart).where(Cart.id == cart.id).with_for_update())
    if cart is None:
        raise RuntimeError("Cart was not available after creating or retrieving it")
    item = await db.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.product_id == product.id)
    )
    quantity = payload.quantity + (item.quantity if item else 0)
    _check_stock(product, quantity)

    if item:
        item.quantity = quantity
    else:
        db.add(CartItem(cart_id=cart.id, product_id=product.id, quantity=quantity))
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cart item conflicts with existing cart or product data",
        ) from exc
    return await _load_cart(db, current_user.id)


@router.patch("/items/{item_id}", response_model=CartOut)
async def update_cart_item(
    item_id: uuid.UUID,
    payload: CartItemUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Cart:
    cart = await db.scalar(
        select(Cart).where(Cart.user_id == current_user.id).with_for_update()
    )
    if not cart:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cart item not found")

    item = await db.scalar(
        select(CartItem).where(CartItem.id == item_id, CartItem.cart_id == cart.id)
    )
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cart item not found")

    product = await db.get(Product, item.product_id)
    if not product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    _check_stock(product, payload.quantity)

    item.quantity = payload.quantity
    await db.commit()
    return await _load_cart(db, current_user.id)


@router.delete("/items/{item_id}", response_model=CartOut)
async def remove_cart_item(
    item_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Cart:
    cart = await db.scalar(
        select(Cart).where(Cart.user_id == current_user.id).with_for_update()
    )
    if not cart:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cart item not found")

    item = await db.scalar(
        select(CartItem).where(CartItem.id == item_id, CartItem.cart_id == cart.id)
    )
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cart item not found")

    await db.delete(item)
    await db.commit()
    return await _load_cart(db, current_user.id)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def clear_cart(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    cart_id = await db.scalar(
        select(Cart.id).where(Cart.user_id == current_user.id).with_for_update()
    )
    if cart_id is not None:
        await db.execute(delete(CartItem).where(CartItem.cart_id == cart_id))
        await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
