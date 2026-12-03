"""Client onboarding for the member app: the gym's waiver and the joining fee.

Both are optional per gym (gym_config.client_onboarding). The rules match
fitnez_main_backend app/services/client_service/onboarding_service.py; keep the two in
step:

* joining fee: one per client, due once the gym enables it, unless the client bought a
  package before ``applies_from`` (an existing member). Taken with the first package
  (wallet or card) or by staff in the dashboard.
* waiver: required once the gym enables it AND has published a version; a new version
  means signing again. ``required_before`` (booking | purchase | both) says what waits
  for the signature.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Optional
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.onboarding import ClientJoiningFee, WaiverSignature, WaiverVersion
from app.models.sales import Sale
from app.models.user_package import UserPackage
from app.models.wallet_transactions import WalletTransaction
from app.schemas.gym_config_value import GymConfigValue

log = logging.getLogger(__name__)

JOINING_FEE_ITEM = "joining_fee"


def _parse_time(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _fee_amount(cfg: GymConfigValue) -> Decimal:
    try:
        return Decimal(str(cfg.client_onboarding.joining_fee.amount or 0)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return Decimal("0")


# ---------------------------------------------------------------- joining fee
def joining_fee_status(db: Session, tenant_id: str, user_id, cfg: GymConfigValue) -> dict:
    """{enabled, required, status: paid|waived|due|exempt|off, amount, currency, label}."""
    fee_cfg = cfg.client_onboarding.joining_fee
    amount = _fee_amount(cfg)
    enabled = bool(fee_cfg.enabled) and amount > 0
    out = {
        "enabled": enabled,
        "required": False,
        "status": "off",
        "amount": float(amount),
        "currency": cfg.resolved_currency(),
        "label": (fee_cfg.label or "Joining fee").strip() or "Joining fee",
    }
    record = (
        db.query(ClientJoiningFee)
        .filter(ClientJoiningFee.tenant_id == tenant_id, ClientJoiningFee.user_id == user_id)
        .first()
    )
    if record is not None:
        out.update(status=record.status, amount=float(record.amount or 0))
        return out
    if not enabled:
        return out
    applies_from = _parse_time(fee_cfg.applies_from)
    if applies_from is not None and (
        db.query(UserPackage.id)
        .filter(UserPackage.user_id == user_id, UserPackage.created_at < applies_from)
        .first()
        is not None
    ):
        out["status"] = "exempt"
        return out
    out.update(required=True, status="due")
    return out


def joining_fee_due(db: Session, tenant_id: str, user_id, cfg: GymConfigValue) -> Optional[dict]:
    """{amount: Decimal, label, currency} to charge with this purchase, or None."""
    fee = joining_fee_status(db, tenant_id, user_id, cfg)
    if not fee["required"]:
        return None
    return {"amount": _fee_amount(cfg), "label": fee["label"], "currency": fee["currency"]}


def record_wallet_fee(db: Session, *, tenant_id: str, user, due: dict) -> ClientJoiningFee:
    """Debit the fee from the (locked) member's wallet and mark it paid. Flushes only."""
    amount: Decimal = due["amount"]
    balance = Decimal(str(user.wallet or 0))
    if balance < amount:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Insufficient wallet balance for the joining fee")
    fee = ClientJoiningFee(
        tenant_id=tenant_id, user_id=user.id, status="paid", amount=amount,
        currency=due["currency"], payment_source="wallet", note="With package purchase (app)",
        created_by=user.id,
    )
    db.add(fee)
    db.flush()
    wallet_txn = WalletTransaction(
        user_id=user.id,
        direction="debit",
        transaction_id=f"JF_{uuid4().hex[:8]}",
        amount=amount,
        currency=due["currency"],
        balance_before=balance,
        balance_after=balance - amount,
        created_by=user.user_type or "member",
        created_by_id=user.id,
        reference_type=JOINING_FEE_ITEM,
    )
    db.add(wallet_txn)
    db.flush()
    sale = Sale(
        tenant_id=tenant_id, user_id=user.id, package_id=fee.id, product_item_type=JOINING_FEE_ITEM,
        type="wallet", wallet_transaction_id=wallet_txn.id, amount=amount,
    )
    db.add(sale)
    db.flush()
    wallet_txn.reference_id = sale.id
    fee.sale_id = sale.id
    user.wallet = balance - amount
    return fee


def record_gateway_fee(db: Session, package_sale: Sale, snapshot: dict) -> Optional[ClientJoiningFee]:
    """A card payment for a package that included the fee (snapshot ``joining_fee``):
    split the fee into its own sale and mark it paid. Idempotent; flushes only."""
    try:
        amount = Decimal(str(snapshot.get("joining_fee") or 0)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    if amount <= 0:
        return None
    existing = (
        db.query(ClientJoiningFee)
        .filter(ClientJoiningFee.tenant_id == package_sale.tenant_id, ClientJoiningFee.user_id == package_sale.user_id)
        .first()
    )
    if existing is not None:
        return existing
    fee = ClientJoiningFee(
        tenant_id=package_sale.tenant_id, user_id=package_sale.user_id, status="paid", amount=amount,
        currency=snapshot.get("currency"), payment_source="gateway", note="With package purchase (app, card)",
        created_by=package_sale.user_id,
    )
    db.add(fee)
    db.flush()
    fee_sale = Sale(
        tenant_id=package_sale.tenant_id, user_id=package_sale.user_id, package_id=fee.id,
        product_item_type=JOINING_FEE_ITEM, type=package_sale.type or "gateway", amount=amount,
        provider_numeric_transaction_id=package_sale.provider_numeric_transaction_id,
    )
    db.add(fee_sale)
    db.flush()
    fee.sale_id = fee_sale.id
    # The card was charged package + fee: keep the package sale at the package's price.
    if package_sale.amount is not None and Decimal(str(package_sale.amount)) >= amount:
        package_sale.amount = Decimal(str(package_sale.amount)) - amount
    return fee


# ---------------------------------------------------------------- waiver
def active_waiver(db: Session, tenant_id: str) -> Optional[WaiverVersion]:
    return (
        db.query(WaiverVersion)
        .filter(WaiverVersion.tenant_id == tenant_id, WaiverVersion.is_active.is_(True))
        .first()
    )


def latest_signature(db: Session, tenant_id: str, user_id) -> Optional[WaiverSignature]:
    return (
        db.query(WaiverSignature)
        .filter(WaiverSignature.tenant_id == tenant_id, WaiverSignature.user_id == user_id)
        .order_by(WaiverSignature.signed_at.desc())
        .first()
    )


def waiver_status(db: Session, tenant_id: str, user_id, cfg: GymConfigValue) -> dict:
    waiver_cfg = cfg.client_onboarding.waiver
    active = active_waiver(db, tenant_id) if waiver_cfg.enabled else None
    latest = latest_signature(db, tenant_id, user_id)
    signed = bool(active and latest and latest.waiver_version_id == active.id)
    return {
        "enabled": bool(waiver_cfg.enabled),
        "required": bool(active) and not signed,
        "signed": signed,
        "signed_at": latest.signed_at if signed else None,
        "version": active.version if active else None,
        "signed_version": latest.version if latest else None,
        "required_before": waiver_cfg.required_before or "booking",
    }


def ensure_waiver_signed(db: Session, tenant_id: str, user, cfg: GymConfigValue, action: str) -> Optional[str]:
    """A message when ``action`` (booking | purchase) must wait for the waiver, else None."""
    status_ = waiver_status(db, tenant_id, user.id, cfg)
    if not status_["required"]:
        return None
    before = status_["required_before"]
    if before == "both" or before == action:
        return "Please sign the gym's waiver in the app (or at the front desk) first."
    return None


def sign_waiver(
    db: Session,
    *,
    tenant_id: str,
    user_id,
    full_name: str,
    answers: dict,
    signature_type: str = "typed",
    signature_data: Any = None,
    emergency_contact: Optional[dict] = None,
    photo_consent: bool = False,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> WaiverSignature:
    version = active_waiver(db, tenant_id)
    if version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This gym has no waiver to sign")
    name = (full_name or "").strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enter your full name to sign")
    answers = answers if isinstance(answers, dict) else {}
    missing = [
        q for q in version.questions or []
        if q.get("required") and (answers.get(q["id"]) is None or str(answers.get(q["id"])).strip() == "")
    ]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Please answer every required question ({len(missing)} unanswered)",
        )
    known = {q["id"] for q in version.questions or []} | {"details"}
    signature = WaiverSignature(
        tenant_id=tenant_id,
        user_id=user_id,
        waiver_version_id=version.id,
        version=version.version,
        full_name=name[:200],
        signature_type="drawn" if signature_type == "drawn" and signature_data else "typed",
        signature_data=signature_data if signature_type == "drawn" else None,
        answers={k: v for k, v in answers.items() if k in known},
        emergency_contact=emergency_contact or None,
        photo_consent=bool(photo_consent),
        channel="app",
        ip_address=(ip_address or "")[:64] or None,
        user_agent=user_agent,
    )
    db.add(signature)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="You already signed this waiver")
    db.refresh(signature)
    return signature


# ---------------------------------------------------------------- combined
def client_onboarding(db: Session, tenant_id: str, user_id, cfg: GymConfigValue) -> dict:
    """For the profile API: what this member still has to do, per the gym's settings."""
    return {
        "waiver": waiver_status(db, tenant_id, user_id, cfg),
        "joining_fee": joining_fee_status(db, tenant_id, user_id, cfg),
    }
