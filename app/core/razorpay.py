import hashlib
import hmac
from typing import Any

import httpx

from app.core.config import settings

RAZORPAY_API_URL = "https://api.razorpay.com/v1"


class PaymentConfigurationError(Exception):
    pass


class PaymentProviderError(Exception):
    pass


def _credentials() -> tuple[str, str]:
    if not settings.razorpay_key_id or not settings.razorpay_key_secret:
        raise PaymentConfigurationError("Razorpay credentials are not configured")
    return settings.razorpay_key_id, settings.razorpay_key_secret


async def _request(
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    credentials = _credentials()
    try:
        async with httpx.AsyncClient(
            base_url=RAZORPAY_API_URL,
            auth=credentials,
            timeout=10.0,
        ) as client:
            response = await client.request(method, path, json=payload)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise PaymentProviderError("Razorpay rejected the payment request") from exc
    except httpx.RequestError as exc:
        raise PaymentProviderError("Could not reach Razorpay") from exc

    try:
        result = response.json()
    except ValueError as exc:
        raise PaymentProviderError("Razorpay returned an invalid response") from exc
    if not isinstance(result, dict):
        raise PaymentProviderError("Razorpay returned an invalid response")
    return result


async def create_order(
    amount: int,
    currency: str,
    receipt: str,
    expire_by: int,
) -> str:
    result = await _request(
        "POST",
        "/orders",
        payload={
            "amount": amount,
            "currency": currency,
            "receipt": receipt,
            "expire_by": expire_by,
        },
    )
    if (
        not isinstance(result.get("id"), str)
        or result.get("amount") != amount
        or result.get("currency") != currency
    ):
        raise PaymentProviderError("Razorpay returned mismatched order details")
    return result["id"]


def verify_checkout_signature(
    provider_order_id: str,
    provider_payment_id: str,
    signature: str,
) -> bool:
    _, secret = _credentials()
    message = f"{provider_order_id}|{provider_payment_id}".encode()
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


async def capture_payment(
    provider_order_id: str,
    provider_payment_id: str,
    amount: int,
    currency: str,
) -> None:
    result = await _request("GET", f"/payments/{provider_payment_id}")
    if (
        result.get("order_id") != provider_order_id
        or result.get("amount") != amount
        or result.get("currency") != currency
    ):
        raise PaymentProviderError("Razorpay payment details do not match the order")

    payment_status = result.get("status")
    if payment_status == "authorized":
        result = await _request(
            "POST",
            f"/payments/{provider_payment_id}/capture",
            payload={"amount": amount, "currency": currency},
        )
        if (
            result.get("order_id") != provider_order_id
            or result.get("amount") != amount
            or result.get("currency") != currency
        ):
            raise PaymentProviderError("Razorpay capture details do not match the order")
        payment_status = result.get("status")
    if payment_status != "captured":
        raise PaymentProviderError("Razorpay payment has not been captured")
