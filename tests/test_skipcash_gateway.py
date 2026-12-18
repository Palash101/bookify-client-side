"""SkipCash gateway with its HTTP calls faked: signing, create, callback, refund."""
from __future__ import annotations

import base64
import hashlib
import hmac

import httpx
import pytest

from app.payments import skipcash_gateway as sc
from app.payments.base import PaymentRequest, PaymentStatus

SETTINGS = {
    "client_id": "client-1",
    "key_id": "key-1",
    "key_secret": "secret-1",
    "webhook_key": "hook-1",
    "callback_base_url": "https://api.example.com/api/v1/client",
    "tenant_id": "ORG-1",
}
PAYMENT = {
    "id": "pay-1",
    "statusId": 2,
    "amount": "25.50",
    "currency": "QAR",
    "transactionId": "order-1",
    "payUrl": "https://skipcashtest.azurewebsites.net/pay/pay-1",
}


def hmac_b64(text: str, key: str) -> str:
    return base64.b64encode(hmac.new(key.encode(), text.encode(), hashlib.sha256).digest()).decode()


def ok(result: dict) -> httpx.Response:
    return httpx.Response(200, json={"resultObj": result, "returnCode": 200, "hasError": False})


@pytest.fixture()
def gateway():
    return sc.SkipCashPaymentGateway(dict(SETTINGS))


def request(**over) -> PaymentRequest:
    data = dict(
        amount=25.5, currency="QAR", order_id="order-1", customer_email="a@example.com",
        customer_name="Asha Rao", metadata={"customer_phone": "+97455123456"},
    )
    data.update(over)
    return PaymentRequest(**data)


def test_signature_skips_empty_fields_and_keeps_order():
    data = {"Uid": "u", "KeyId": "k", "Amount": "10.00", "FirstName": "", "Email": "e@x.com", "Custom1": None}
    assert sc.sign(sc.CREATE_PAYMENT_SIGNED_FIELDS, data, "s") == hmac_b64(
        "Uid=u,KeyId=k,Amount=10.00,Email=e@x.com", "s"
    )


def test_create_payment_signs_body_and_puts_tenant_in_urls(gateway, monkeypatch):
    sent = {}

    def post(url, json, headers, timeout):
        sent.update(url=url, body=json, headers=headers)
        return ok(PAYMENT)

    monkeypatch.setattr(sc.httpx, "post", post)
    resp = gateway.create_payment(request())

    body = sent["body"]
    assert sent["url"] == "https://skipcashtest.azurewebsites.net/api/v1/payments"
    assert body["Amount"] == "25.50" and body["FirstName"] == "Asha" and body["LastName"] == "Rao"
    assert body["TransactionId"] == "order-1"
    assert body["ReturnUrl"] == "https://api.example.com/api/v1/client/callback/skipcash?tenant_id=ORG-1"
    assert body["WebhookUrl"] == body["ReturnUrl"]
    assert sent["headers"]["Authorization"] == sc.sign(sc.CREATE_PAYMENT_SIGNED_FIELDS, body, "secret-1")
    assert resp.success and resp.transaction_id == "pay-1" and resp.payment_url == PAYMENT["payUrl"]


def test_non_qar_and_missing_phone_fail_without_calling_skipcash(gateway, monkeypatch):
    monkeypatch.setattr(sc.httpx, "post", lambda *a, **k: pytest.fail("must not call SkipCash"))
    assert not gateway.create_payment(request(currency="USD")).success
    assert "phone" in gateway.create_payment(request(metadata={})).error_message


def test_api_error_is_returned_not_raised(gateway, monkeypatch):
    monkeypatch.setattr(
        sc.httpx, "post",
        lambda *a, **k: httpx.Response(400, json={"hasError": True, "errorMessage": "Missing or invalid key"}),
    )
    resp = gateway.create_payment(request())
    assert not resp.success and "Missing or invalid key" in resp.error_message


def test_return_redirect_reads_status_from_api(gateway, monkeypatch):
    seen = {}

    def get(url, headers, timeout):
        seen.update(url=url, headers=headers)
        return ok(PAYMENT)

    monkeypatch.setattr(sc.httpx, "get", get)
    result = gateway.handle_callback({"id": "pay-1", "statusId": "4"})  # query says failed; API says paid

    assert seen["url"].endswith("/api/v1/payments/pay-1") and seen["headers"]["Authorization"] == "client-1"
    assert result.status == PaymentStatus.SUCCESS and result.success
    assert result.order_id == "order-1" and result.transaction_id == "pay-1" and result.amount == 25.5


def test_webhook_with_valid_signature_is_processed(gateway, monkeypatch):
    monkeypatch.setattr(sc.httpx, "get", lambda *a, **k: ok(PAYMENT))
    body = {"PaymentId": "pay-1", "Amount": "25.50", "StatusId": 2, "TransactionId": "order-1", "VisaId": "v1"}
    signature = hmac_b64("PaymentId=pay-1,Amount=25.50,StatusId=2,TransactionId=order-1,VisaId=v1", "hook-1")

    result = gateway.handle_callback({**body, "authorization": signature})
    assert result.success and result.status == PaymentStatus.SUCCESS


def test_webhook_with_bad_signature_is_rejected(gateway, monkeypatch):
    monkeypatch.setattr(sc.httpx, "get", lambda *a, **k: pytest.fail("must not call SkipCash"))
    result = gateway.handle_callback({"PaymentId": "pay-1", "StatusId": 2, "authorization": "forged"})
    assert not result.success and result.order_id == ""


@pytest.mark.parametrize("status_id,expected", [
    (0, PaymentStatus.PENDING), (3, PaymentStatus.CANCELLED), (4, PaymentStatus.FAILED),
    (5, PaymentStatus.FAILED), (6, PaymentStatus.REFUNDED),
])
def test_status_mapping(status_id, expected):
    assert sc.SkipCashPaymentGateway._map_status(status_id) == expected


def test_refund_is_signed_over_id_and_key_id(gateway, monkeypatch):
    sent = {}

    def post(url, json, headers, timeout):
        sent.update(url=url, body=json, headers=headers)
        return ok({"refundId": "r-1"})

    monkeypatch.setattr(sc.httpx, "post", post)
    resp = gateway.refund_payment("pay-1", 10)

    assert sent["url"].endswith("/api/v1/payments/refund") and sent["body"]["Amount"] == "10.00"
    assert sent["headers"]["Authorization"] == hmac_b64("Id=pay-1,KeyId=key-1", "secret-1")
    assert resp.success and resp.refund_id == "r-1"


def test_missing_settings_raise():
    with pytest.raises(ValueError, match="key_secret"):
        sc.SkipCashPaymentGateway({k: v for k, v in SETTINGS.items() if k != "key_secret"})
