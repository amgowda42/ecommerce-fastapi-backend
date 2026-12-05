import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class PaymentCreateOut(BaseModel):
    order_id: uuid.UUID
    razorpay_key_id: str
    razorpay_order_id: str
    amount: int
    currency: str
    expires_at: datetime


class PaymentVerifyIn(BaseModel):
    razorpay_order_id: str = Field(min_length=1, max_length=64)
    razorpay_payment_id: str = Field(min_length=1, max_length=64)
    razorpay_signature: str = Field(min_length=1, max_length=128)


class PaymentVerifyOut(BaseModel):
    order_id: uuid.UUID
    status: str
    razorpay_payment_id: str
