import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.razorpay import (
    PaymentConfigurationError,
    PaymentProviderError,
    capture_payment,
    create_order as create_razorpay_order,
    verify_checkout_signature,
)
from app.db.database import get_db
from app.models.cart import Cart
from app.models.cart_item import CartItem
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.payment_attempt import PaymentAttempt
from app.models.product import Product
from app.models.user import User
from app.schemas.order import CheckoutCreate, OrderOut, OrderStatus
from app.schemas.payment import PaymentCreateOut, PaymentVerifyIn, PaymentVerifyOut

router = APIRouter(prefix="/orders", tags=["orders"])


def _order_query(user_id: uuid.UUID):
    return (
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.user_id == user_id)
    )


@router.post(
    "/checkout",
    response_model=OrderOut,
    status_code=status.HTTP_201_CREATED,
)
async def checkout(
    payload: CheckoutCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Order:
    cart = await db.scalar(
        select(Cart)
        .where(Cart.user_id == current_user.id)
        .with_for_update()
    )
    if not cart:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cart is empty")

    cart_items_result = await db.execute(
        select(CartItem)
        .where(CartItem.cart_id == cart.id)
        .order_by(CartItem.product_id)
        .with_for_update()
    )
    cart_items = list(cart_items_result.scalars().all())
    if not cart_items:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cart is empty")

    product_ids = [item.product_id for item in cart_items]
    products_result = await db.execute(
        select(Product)
        .where(Product.id.in_(product_ids))
        .order_by(Product.id)
        .with_for_update()
    )
    products = {product.id: product for product in products_result.scalars().all()}

    for item in cart_items:
        product = products.get(item.product_id)
        if not product or not product.is_active:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="One or more cart products are no longer available",
            )
        if item.quantity > product.stock_quantity:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Insufficient stock for product '{product.name}'",
            )

    total_amount = sum(
        (products[item.product_id].price * item.quantity for item in cart_items),
        Decimal("0.00"),
    )
    shipping = payload.shipping_address
    order = Order(
        user_id=current_user.id,
        status=OrderStatus.PENDING.value,
        total_amount=total_amount,
        shipping_name=shipping.recipient_name,
        shipping_phone=shipping.phone,
        shipping_address_line1=shipping.address_line1,
        shipping_address_line2=shipping.address_line2,
        shipping_city=shipping.city,
        shipping_region=shipping.region,
        shipping_postal_code=shipping.postal_code,
        shipping_country=shipping.country,
    )
    db.add(order)
    try:
        await db.flush()
        for item in cart_items:
            product = products[item.product_id]
            db.add(
                OrderItem(
                    order_id=order.id,
                    product_id=product.id,
                    product_name=product.name,
                    product_slug=product.slug,
                    unit_price=product.price,
                    quantity=item.quantity,
                )
            )
            product.stock_quantity -= item.quantity
            await db.delete(item)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Checkout could not be completed because the cart or inventory changed",
        ) from exc

    order_result = await db.execute(_order_query(current_user.id).where(Order.id == order.id))
    created_order = order_result.scalar_one_or_none()
    if created_order is None:
        raise RuntimeError("Order was not available after checkout")
    return created_order


@router.post(
    "/{order_id}/payment",
    response_model=PaymentCreateOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_payment(
    order_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PaymentCreateOut:
    order = await db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == current_user.id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    if order.status != OrderStatus.PENDING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Payment can only be started for a pending order",
        )

    amount_minor = int(order.total_amount * 100)
    if amount_minor <= 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Zero-value orders cannot be paid through Razorpay",
        )

    now = datetime.now(timezone.utc)
    attempt = await db.scalar(
        select(PaymentAttempt)
        .where(
            PaymentAttempt.order_id == order.id,
            PaymentAttempt.status == "created",
        )
        .with_for_update()
    )
    if attempt and attempt.expires_at <= now:
        attempt.status = "expired"
        await db.flush()
        attempt = None

    if attempt is None:
        expires_at = now + timedelta(minutes=15)
        try:
            provider_order_id = await create_razorpay_order(
                amount_minor,
                settings.payment_currency,
                str(order.id),
                int(expires_at.timestamp()),
            )
        except PaymentConfigurationError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Razorpay is not configured",
            ) from exc
        except PaymentProviderError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not create a Razorpay payment order",
            ) from exc

        attempt = PaymentAttempt(
            order_id=order.id,
            provider_order_id=provider_order_id,
            amount_minor=amount_minor,
            currency=settings.payment_currency,
            status="created",
            expires_at=expires_at,
        )
        db.add(attempt)
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A payment session was created concurrently; retry the request",
            ) from exc

    return PaymentCreateOut(
        order_id=order.id,
        razorpay_key_id=settings.razorpay_key_id,
        razorpay_order_id=attempt.provider_order_id,
        amount=attempt.amount_minor,
        currency=attempt.currency,
        expires_at=attempt.expires_at,
    )


@router.post(
    "/{order_id}/payment/verify",
    response_model=PaymentVerifyOut,
)
async def verify_payment(
    order_id: uuid.UUID,
    payload: PaymentVerifyIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PaymentVerifyOut:
    order = await db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == current_user.id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")

    attempt = await db.scalar(
        select(PaymentAttempt)
        .where(
            PaymentAttempt.order_id == order.id,
            PaymentAttempt.provider_order_id == payload.razorpay_order_id,
        )
        .with_for_update()
    )
    if not attempt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment session not found")

    try:
        signature_valid = verify_checkout_signature(
            payload.razorpay_order_id,
            payload.razorpay_payment_id,
            payload.razorpay_signature,
        )
    except PaymentConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Razorpay is not configured",
        ) from exc
    if not signature_valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Razorpay payment signature is invalid",
        )

    if order.status == OrderStatus.PAID.value:
        if attempt.provider_payment_id != payload.razorpay_payment_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The order has already been paid with a different payment",
            )
        return PaymentVerifyOut(
            order_id=order.id,
            status=order.status,
            razorpay_payment_id=payload.razorpay_payment_id,
        )
    if order.status != OrderStatus.PENDING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Payment cannot be verified for this order",
        )
    if attempt.status != "created":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This payment session is no longer active",
        )
    try:
        await capture_payment(
            attempt.provider_order_id,
            payload.razorpay_payment_id,
            attempt.amount_minor,
            attempt.currency,
        )
    except PaymentConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Razorpay is not configured",
        ) from exc
    except PaymentProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Razorpay has not confirmed a captured payment",
        ) from exc

    attempt.provider_payment_id = payload.razorpay_payment_id
    attempt.status = "captured"
    order.status = OrderStatus.PAID.value
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Payment was already recorded",
        ) from exc

    return PaymentVerifyOut(
        order_id=order.id,
        status=order.status,
        razorpay_payment_id=payload.razorpay_payment_id,
    )


@router.get("", response_model=list[OrderOut])
async def list_orders(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[Order]:
    result = await db.execute(
        _order_query(current_user.id)
        .order_by(Order.created_at.desc(), Order.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return list(result.scalars().all())


@router.get("/{order_id}", response_model=OrderOut)
async def get_order(
    order_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Order:
    result = await db.execute(_order_query(current_user.id).where(Order.id == order_id))
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    return order


@router.post("/{order_id}/cancel", response_model=OrderOut)
async def cancel_order(
    order_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Order:
    order = await db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == current_user.id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    if order.status != OrderStatus.PENDING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only pending orders can be cancelled",
        )

    attempt = await db.scalar(
        select(PaymentAttempt)
        .where(
            PaymentAttempt.order_id == order.id,
            PaymentAttempt.status == "created",
        )
        .with_for_update()
    )
    if attempt:
        if attempt.expires_at > datetime.now(timezone.utc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Wait for the payment session to expire before cancelling this order",
            )
        attempt.status = "expired"

    items_result = await db.execute(
        select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.product_id)
    )
    items = list(items_result.scalars().all())
    product_ids = [item.product_id for item in items if item.product_id is not None]
    if product_ids:
        products_result = await db.execute(
            select(Product)
            .where(Product.id.in_(product_ids))
            .order_by(Product.id)
            .with_for_update()
        )
        products = {product.id: product for product in products_result.scalars().all()}
        for item in items:
            if item.product_id is not None and item.product_id in products:
                products[item.product_id].stock_quantity += item.quantity

    order.status = OrderStatus.CANCELLED.value
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order cancellation could not be completed",
        ) from exc

    result = await db.execute(_order_query(current_user.id).where(Order.id == order.id))
    cancelled_order = result.scalar_one_or_none()
    if cancelled_order is None:
        raise RuntimeError("Order was not available after cancellation")
    return cancelled_order
