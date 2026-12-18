"""
SkipCash Payment Gateway Implementation (Qatar, QAR only).

Docs: https://dev.skipcash.app/doc/

Settings keys (tenant `settings` row, setting_key='payment_gateway', value.type='skipcash'):
  - client_id         : Client ID   (auth header for GET /api/v1/payments/{id})
  - key_id            : Key ID      (sent in the signed body)
  - key_secret        : Key Secret  (HMAC key for signed requests; "secret_key" also accepted)
  - callback_base_url : Base URL of this API (e.g. https://api.example.com/api/v1/client)
  - webhook_key       : (optional) Webhook Key — when set, webhook signatures are verified
  - mode              : "live" | "test"  (default: "test")
  - default_phone     : (optional) used when the member has no phone (SkipCash requires one)
  - tenant_id         : injected by the factory; put in ReturnUrl / WebhookUrl so the
                        callback (which has no X-Tenant-Key) knows which gym it is for.

Flow:
  1. create_payment -> POST /api/v1/payments (signed) -> payUrl.
  2. Shopper is sent back to ReturnUrl?id=<paymentId>&tenant_id=... (GET), and SkipCash
     POSTs a signed webhook to WebhookUrl?tenant_id=...
  3. Both land on /callback/skipcash -> handle_callback, which re-reads the payment from
     the API, so the status never comes from the browser.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional
from urllib.parse import urlencode

import httpx

from .base import (
    BasePaymentGateway,
    CallbackResult,
    GatewayType,
    PaymentRequest,
    PaymentResponse,
    PaymentStatus,
    RefundResponse,
)

logger = logging.getLogger(__name__)

SKIPCASH_BASE_URLS = {
    "live": "https://api.skipcash.app",
    "test": "https://skipcashtest.azurewebsites.net",
}

# Ordered field lists that are HMAC-signed. Order is mandatory; empty values are skipped.
CREATE_PAYMENT_SIGNED_FIELDS = (
    "Uid", "KeyId", "Amount", "FirstName", "LastName", "Phone", "Email",
    "Street", "City", "State", "Country", "PostalCode", "TransactionId", "Custom1",
)
WEBHOOK_SIGNED_FIELDS = ("PaymentId", "Amount", "StatusId", "TransactionId", "Custom1", "VisaId")
REFUND_SIGNED_FIELDS = ("Id", "KeyId")

# SkipCash statusId -> our status
_STATUS_MAP = {
    0: PaymentStatus.PENDING,    # new
    1: PaymentStatus.PENDING,    # pending
    2: PaymentStatus.SUCCESS,    # paid
    3: PaymentStatus.CANCELLED,  # canceled (abandoned / expired)
    4: PaymentStatus.FAILED,     # failed
    5: PaymentStatus.FAILED,     # rejected
    6: PaymentStatus.REFUNDED,   # refunded
    7: PaymentStatus.SUCCESS,    # pending refund — the money was captured
    8: PaymentStatus.SUCCESS,    # refund failed — the money is still captured
    12: PaymentStatus.PENDING,   # in progress
}


def sign(fields: tuple[str, ...], data: dict[str, Any], secret: str) -> str:
    """Base64(HMAC-SHA256("K1=v1,K2=v2,...")) over the non-empty fields, in order."""
    parts = []
    for key in fields:
        value = data.get(key)
        if value is None or value == "":
            continue
        if isinstance(value, bool):
            value = "true" if value else "false"
        elif isinstance(value, float):
            value = "%.15g" % value  # 250.0 -> "250", as SkipCash's own string form
        parts.append(f"{key}={value}")
    digest = hmac.new(secret.encode(), ",".join(parts).encode(), hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def _amount(value: Any) -> str:
    """10 -> "10.00" (SkipCash wants a 2-decimal string, also inside the signature)."""
    return str(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _split_name(full_name: str) -> tuple[str, str]:
    parts = (full_name or "").strip().split(None, 1)
    first = parts[0] if parts else "Customer"
    last = parts[1] if len(parts) > 1 else first
    return first, last


class SkipCashPaymentGateway(BasePaymentGateway):

    GATEWAY_TYPE = GatewayType.SKIPCASH

    # ------------------------------------------------------------------
    # Init / Validation
    # ------------------------------------------------------------------

    def _validate_settings(self) -> None:
        if not self.settings.get("key_secret") and self.settings.get("secret_key"):
            self.settings = {**self.settings, "key_secret": self.settings["secret_key"]}

        required = ["client_id", "key_id", "key_secret", "callback_base_url"]
        missing = [k for k in required if not self.settings.get(k)]
        if missing:
            raise ValueError(f"SkipCash gateway missing settings: {missing}")

        self._mode = (self.settings.get("mode") or "test").lower()
        self._base_url = SKIPCASH_BASE_URLS.get(self._mode, SKIPCASH_BASE_URLS["test"])

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _callback_url(self) -> str:
        url = self.get_callback_url(self.settings["callback_base_url"])
        tenant_id = self.settings.get("tenant_id")
        if tenant_id:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}{urlencode({'tenant_id': tenant_id})}"
        return url

    def _signed_post(self, path: str, fields: tuple[str, ...], body: dict[str, Any]) -> dict:
        resp = httpx.post(
            f"{self._base_url}{path}",
            json=body,
            headers={
                "Authorization": sign(fields, body, self.settings["key_secret"]),
                "Content-Type": "application/json",
            },
            timeout=20,
        )
        return self._unwrap(resp)

    def _get_payment(self, payment_id: str) -> dict:
        resp = httpx.get(
            f"{self._base_url}/api/v1/payments/{payment_id}",
            headers={"Authorization": self.settings["client_id"]},
            timeout=20,
        )
        return self._unwrap(resp)

    @staticmethod
    def _unwrap(resp: httpx.Response) -> dict:
        try:
            data = resp.json()
        except ValueError:
            raise RuntimeError(f"SkipCash HTTP {resp.status_code}: {resp.text[:300]}")
        if (
            resp.status_code >= 400
            or not isinstance(data, dict)
            or data.get("hasError")
            or data.get("hasValidationError")
        ):
            message = None
            if isinstance(data, dict):
                message = data.get("errorMessage") or data.get("validationErrors") or data.get("message")
            raise RuntimeError(f"SkipCash error (HTTP {resp.status_code}): {message or data}")
        result = data.get("resultObj")
        if not isinstance(result, dict):
            raise RuntimeError(f"SkipCash returned no resultObj: {data}")
        return result

    @staticmethod
    def _map_status(status_id: Any) -> PaymentStatus:
        try:
            return _STATUS_MAP.get(int(status_id), PaymentStatus.PENDING)
        except (TypeError, ValueError):
            return PaymentStatus.PENDING

    def _result_from_payment(self, payment: dict, fallback_id: str) -> CallbackResult:
        status = self._map_status(payment.get("statusId"))
        amount = payment.get("amount")
        return CallbackResult(
            success=status == PaymentStatus.SUCCESS,
            order_id=str(payment.get("transactionId") or ""),
            transaction_id=str(payment.get("id") or fallback_id),
            status=status,
            gateway=self.GATEWAY_TYPE,
            amount=float(amount) if amount not in (None, "") else None,
            currency=payment.get("currency") or "QAR",
            raw_payload=payment,
        )

    def _failed(self, transaction_id: Optional[str], message: str, raw: Optional[dict] = None) -> CallbackResult:
        return CallbackResult(
            success=False,
            order_id="",
            transaction_id=transaction_id,
            status=PaymentStatus.FAILED,
            gateway=self.GATEWAY_TYPE,
            error_message=message,
            raw_payload=raw or {},
        )

    # ------------------------------------------------------------------
    # Core interface
    # ------------------------------------------------------------------

    def create_payment(self, request: PaymentRequest) -> PaymentResponse:
        if request.currency.upper() != "QAR":
            return PaymentResponse(
                success=False,
                gateway=self.GATEWAY_TYPE,
                error_message=f"SkipCash only supports QAR (got {request.currency}).",
            )

        phone = str(request.metadata.get("customer_phone") or self.settings.get("default_phone") or "").strip()
        if not phone:
            return PaymentResponse(
                success=False,
                gateway=self.GATEWAY_TYPE,
                error_message="A phone number is required to pay with SkipCash. Add one to your profile.",
            )

        first, last = _split_name(request.customer_name)
        callback_url = self._callback_url()
        body: dict[str, Any] = {
            "Uid": str(uuid.uuid4()),
            "KeyId": self.settings["key_id"],
            "Amount": _amount(request.amount),
            "FirstName": first[:60],
            "LastName": last[:60],
            "Phone": phone,
            "Email": request.customer_email,
            "TransactionId": request.order_id,
            "Custom1": self.settings.get("tenant_id") or "",
            # Body-only (not part of the signature):
            "Subject": (request.description or f"Order {request.order_id}")[:100],
            "ReturnUrl": callback_url,
            "WebhookUrl": callback_url,
        }
        body = {k: v for k, v in body.items() if v not in (None, "")}

        try:
            result = self._signed_post("/api/v1/payments", CREATE_PAYMENT_SIGNED_FIELDS, body)
        except Exception as exc:
            self._log_error("create_payment failed", exc)
            return PaymentResponse(success=False, gateway=self.GATEWAY_TYPE, error_message=str(exc))

        if not result.get("payUrl") or not result.get("id"):
            return PaymentResponse(
                success=False,
                gateway=self.GATEWAY_TYPE,
                error_message="SkipCash did not return a payment URL.",
                raw_response=result,
            )

        return PaymentResponse(
            success=True,
            gateway=self.GATEWAY_TYPE,
            payment_url=result["payUrl"],
            transaction_id=str(result["id"]),
            status=PaymentStatus.PENDING,
            raw_response=result,
        )

    def handle_callback(self, payload: dict[str, Any]) -> CallbackResult:
        """
        Two shapes reach here:
          - Webhook (POST JSON): {PaymentId, Amount, StatusId, TransactionId, Custom1, VisaId}
            with an HMAC signature in "authorization" (added by the route).
          - Shopper return (GET): ?id=<paymentId>&statusId=...
        Either way the status is read back from the SkipCash API.
        """
        payment_id = payload.get("PaymentId") or payload.get("id")
        if not payment_id:
            return self._failed(None, "Missing PaymentId / id in SkipCash callback")
        payment_id = str(payment_id)

        if payload.get("PaymentId"):
            webhook_key = self.settings.get("webhook_key")
            if webhook_key:
                expected = sign(WEBHOOK_SIGNED_FIELDS, payload, webhook_key)
                provided = str(payload.get("authorization") or "").strip()
                if not hmac.compare_digest(expected, provided):
                    logger.warning("SkipCash webhook signature mismatch (payment_id=%s)", payment_id)
                    return self._failed(payment_id, "Invalid SkipCash webhook signature")

        try:
            payment = self._get_payment(payment_id)
        except Exception as exc:
            self._log_error("handle_callback failed", exc)
            return self._failed(payment_id, str(exc))
        return self._result_from_payment(payment, payment_id)

    def verify_payment(self, transaction_id: str) -> CallbackResult:
        try:
            payment = self._get_payment(transaction_id)
        except Exception as exc:
            self._log_error("verify_payment failed", exc)
            return self._failed(transaction_id, str(exc))
        return self._result_from_payment(payment, transaction_id)

    def refund_payment(
        self,
        transaction_id: str,
        amount: float,
        reason: str = "",
    ) -> RefundResponse:
        body: dict[str, Any] = {
            "Id": transaction_id,
            "KeyId": self.settings["key_id"],
            "Amount": _amount(amount),
        }
        try:
            result = self._signed_post("/api/v1/payments/refund", REFUND_SIGNED_FIELDS, body)
        except Exception as exc:
            self._log_error("refund_payment failed", exc)
            return RefundResponse(
                success=False,
                refund_id=None,
                transaction_id=transaction_id,
                amount=amount,
                gateway=self.GATEWAY_TYPE,
                error_message=str(exc),
            )
        return RefundResponse(
            success=True,
            refund_id=str(result.get("refundId") or result.get("id") or ""),
            transaction_id=transaction_id,
            amount=amount,
            gateway=self.GATEWAY_TYPE,
        )
