import uuid
from datetime import datetime
from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, computed_field


class OrderStatus(str, Enum):
    PENDING = "pending"
    PAID = "paid"
    CANCELLED = "cancelled"


class ShippingAddressIn(BaseModel):
    recipient_name: str = Field(min_length=2, max_length=255)
    phone: str = Field(min_length=7, max_length=32)
    address_line1: str = Field(min_length=1, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str = Field(min_length=1, max_length=100)
    region: str = Field(min_length=1, max_length=100)
    postal_code: str = Field(min_length=1, max_length=32)
    country: str = Field(min_length=2, max_length=100)


class CheckoutCreate(BaseModel):
    shipping_address: ShippingAddressIn


class ShippingAddressOut(BaseModel):
    recipient_name: str
    phone: str
    address_line1: str
    address_line2: str | None
    city: str
    region: str
    postal_code: str
    country: str


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID | None
    product_name: str
    product_slug: str
    unit_price: Decimal
    quantity: int

    @computed_field
    @property
    def line_total(self) -> Decimal:
        return self.unit_price * self.quantity


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: OrderStatus
    items: list[OrderItemOut]
    total_amount: Decimal
    shipping_address: ShippingAddressOut
    created_at: datetime
    updated_at: datetime
